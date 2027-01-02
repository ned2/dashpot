"""Start a language server on a checkout, ask it questions, and stop it."""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import IO, Self
from urllib.parse import unquote, urlsplit

from pydantic import TypeAdapter, ValidationError

from ..core.commands import group_runs, inherited_environment
from ..core.pydantic import describe_validation_error
from .language import ServerProgram
from .model import CodeMapError
from .protocol import (
    INCOMING,
    INITIALIZED,
    ITEMS,
    LOCATIONS,
    MESSAGE,
    OUTGOING,
    TYPES,
    WARNING,
    CallHierarchyItem,
    IncomingCall,
    Location,
    OutgoingCall,
    Position,
    Said,
    SettingsRequest,
    TypeHierarchyItem,
)

# How long a server told to stop has before it is killed.
_STOP_GRACE = 1.0
# How long what was killed is given to go before every process is looked at, which
# takes some milliseconds, and how long there is then between two looks.
_KILL_TIME = 0.03
_LOOK_INTERVAL = 0.05


class LanguageServer:
    """One running language server, asked one question at a time.

    ``program`` says what the server is always started with, and ``argv`` which
    file of that name to run.
    ``settings`` are its answer to a server that asks how it is set up, by
    section. Each question is given ``timeout`` seconds. What is written to the
    server goes through a thread of its own, since a server that has stopped
    reading would otherwise hold up the command for good.
    """

    def __init__(
        self,
        program: ServerProgram,
        argv: tuple[str, ...],
        root: Path,
        *,
        timeout: float,
        settings: Mapping[str, object],
        path: str | None = None,
    ) -> None:
        self.name = program.name
        self.needs_showing = program.needs_showing
        self.knows_filled_parameters = program.knows_filled_parameters
        self._options = program.options
        self._root = root
        self._timeout = timeout
        self._settings = settings
        self._answers: queue.Queue[dict[str, object] | None] = queue.Queue()
        self._outbox: queue.Queue[bytes | None] = queue.Queue()
        self._complaints: list[str] = []
        self._opened: set[Path] = set()
        # Whether it can say which classes build on one.
        self.knows_subclasses = False
        self._asked = 0
        self._stopped = False
        # Held while it ends, so that no one goes on before it has.
        self._stopping = threading.Lock()
        try:
            self._process = subprocess.Popen(
                argv,
                cwd=root,
                env={
                    **inherited_environment(),
                    **({} if path is None else {"PATH": path}),
                    **program.environment,
                },
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                # Ctrl-C is the command's to handle, and a group of its own is
                # how the server is stopped with all it started.
                start_new_session=True,
            )
        except OSError as exc:
            raise CodeMapError(f"{self.name} did not start: {exc}") from exc
        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._stdin: IO[bytes] = self._process.stdin
        self._stdout: IO[bytes] = self._process.stdout
        self._threads = [
            threading.Thread(target=work, name=f"codeflow-{word}", daemon=True)
            for word, work in (("read", self._read), ("write", self._write))
        ]
        try:
            for thread in self._threads:
                thread.start()
            self._initialize()
        except BaseException:
            self.stop()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    def open(self, path: Path, document_kind: str, text: str) -> None:
        """Show the server a file, which it may need before it answers about it.

        A file that it has been shown is open until the server stops.
        """
        if path in self._opened:
            return
        self._opened.add(path)
        document = {
            "uri": path.as_uri(),
            "languageId": document_kind,
            "version": 1,
            "text": text,
        }
        self._send("textDocument/didOpen", {"textDocument": document})

    def call_items(self, path: Path, place: Position) -> list[CallHierarchyItem]:
        """What the name at a place is, for the server to give the calls of."""
        method = "textDocument/prepareCallHierarchy"
        return self._ask(method, _at(path, place), ITEMS) or []

    def incoming_calls(self, item: CallHierarchyItem) -> list[IncomingCall]:
        """What calls an item."""
        params = {"item": item.model_dump(by_alias=True, exclude_unset=True)}
        return self._ask("callHierarchy/incomingCalls", params, INCOMING) or []

    def outgoing_calls(self, item: CallHierarchyItem) -> list[OutgoingCall]:
        """What an item calls."""
        params = {"item": item.model_dump(by_alias=True, exclude_unset=True)}
        return self._ask("callHierarchy/outgoingCalls", params, OUTGOING) or []

    def references(
        self, path: Path, place: Position, *, declared: bool = False
    ) -> list[Location]:
        """Each use of the name at a place, with where it is ``declared`` or not."""
        params = _at(path, place) | {"context": {"includeDeclaration": declared}}
        return _listed(self._ask("textDocument/references", params, LOCATIONS))

    def definitions(self, path: Path, place: Position) -> list[Location]:
        """Where what the name at a place stands for is defined."""
        params = _at(path, place)
        return _listed(self._ask("textDocument/definition", params, LOCATIONS))

    def subclasses(self, path: Path, place: Position) -> list[TypeHierarchyItem]:
        """The classes that build directly on the one at a place."""
        method = "textDocument/prepareTypeHierarchy"
        items = self._ask(method, _at(path, place), TYPES) or []
        found: list[TypeHierarchyItem] = []
        for item in items[:1]:
            params = {"item": item.model_dump(by_alias=True, exclude_unset=True)}
            found += self._ask("typeHierarchy/subtypes", params, TYPES) or []
        return found

    @property
    def complaints(self) -> tuple[str, ...]:
        """What the server has said is wrong, each once."""
        return tuple(dict.fromkeys(self._complaints))

    def stop(self) -> None:
        """End the server and what it started, whatever state it is in."""
        with self._stopping:
            # Whoever comes second has waited for the first.
            if not self._stopped:
                self._stopped = True
                self._end()

    def _end(self) -> None:
        self._outbox.put(None)
        self._signal(signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            self._process.wait(_STOP_GRACE)
        # What the server started may not have ended with it.
        self._signal(signal.SIGKILL)
        self._process.wait()
        # Nothing of it is left in the checkout, which may be about to be removed.
        killed = time.monotonic()
        while self._is_left() and (waited := time.monotonic() - killed) < _STOP_GRACE:
            if waited < _KILL_TIME:
                time.sleep(0.005)
            elif group_runs(self._process):
                time.sleep(_LOOK_INTERVAL)
            else:
                # Only zombies, which hold nothing: some containers never reap them.
                break
        for thread in self._threads:
            if thread.ident is not None:
                # Each ends with its pipe, unless something that left the
                # server's group still holds the other end.
                thread.join(_STOP_GRACE)

    def _is_left(self) -> bool:
        """Whether the server's group still has a process, be it a zombie."""
        try:
            os.killpg(self._process.pid, 0)
        except OSError:
            return False
        return True

    def _signal(self, number: signal.Signals) -> None:
        with suppress(OSError):
            os.killpg(self._process.pid, number)

    def _initialize(self) -> None:
        folder = {"uri": self._root.as_uri(), "name": self._root.name}
        params = {
            "processId": os.getpid(),
            "rootUri": self._root.as_uri(),
            "workspaceFolders": [folder],
            "initializationOptions": dict(self._options),
            "capabilities": {
                "workspace": {"configuration": True, "workspaceFolders": True},
                "textDocument": {
                    "callHierarchy": {},
                    "typeHierarchy": {},
                    "definition": {"linkSupport": False},
                },
            },
        }
        answer = self._ask("initialize", params, INITIALIZED)
        if not answer.capabilities.call_hierarchy_provider:
            raise CodeMapError(
                f"this version of {self.name} cannot say what calls what"
            )
        self.knows_subclasses = bool(answer.capabilities.type_hierarchy_provider)
        self._send("initialized", {})

    def _ask[T](
        self, method: str, params: Mapping[str, object], shape: TypeAdapter[T]
    ) -> T:
        self._asked += 1
        asked = self._asked
        self._send(method, params, identity=asked)
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                answer = self._answers.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise CodeMapError(
                    f"{self.name} did not answer {method} within {self._timeout:g}s"
                ) from None
            if answer is None:
                raise CodeMapError(f"{self.name} stopped before answering {method}")
            if answer.get("id") == asked:
                break
        if (error := answer.get("error")) is not None:
            said = error.get("message") if isinstance(error, dict) else None
            raise CodeMapError(
                f"{self.name} refused {method}: {said or 'no reason given'}"
            )
        try:
            return shape.validate_python(answer.get("result"))
        except ValidationError as exc:
            raise CodeMapError(
                f"{self.name} gave an answer to {method} that Dashpot cannot read: "
                f"{describe_validation_error(exc)}"
            ) from exc

    def _send(
        self, method: str, params: Mapping[str, object], *, identity: int | None = None
    ) -> None:
        message: dict[str, object] = {"method": method, "params": params}
        if identity is not None:
            message["id"] = identity
        self._post(message)

    def _post(self, message: Mapping[str, object]) -> None:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        self._outbox.put(b"Content-Length: %d\r\n\r\n" % len(body) + body)

    def _write(self) -> None:
        # A server that has ended is told of by what reads its answers.
        with suppress(OSError), self._stdin:
            while (message := self._outbox.get()) is not None:
                self._stdin.write(message)
                self._stdin.flush()

    def _read(self) -> None:
        # What is no message of the protocol ends the conversation, as the
        # server's own end does.
        with suppress(OSError, ValueError), self._stdout:
            while (message := _receive(self._stdout)) is not None:
                if "method" not in message:
                    self._answers.put(message)
                elif "id" in message:
                    # A server waits on the questions it asks its client.
                    self._post({"id": message["id"], "result": self._reply(message)})
                elif message["method"] == "window/showMessage":
                    said = Said.model_validate(message.get("params"))
                    if said.type <= WARNING:
                        self._complaints.append(said.message.strip())
        self._answers.put(None)

    def _reply(self, message: Mapping[str, object]) -> object:
        if message["method"] != "workspace/configuration":
            return None
        wanted = SettingsRequest.model_validate(message.get("params"))
        return [self._settings.get(one.section or "", {}) for one in wanted.items]


def _receive(stream: IO[bytes]) -> dict[str, object] | None:
    length = 0
    while line := stream.readline():
        if not line.strip():
            return MESSAGE.validate_json(stream.read(length))
        name, _, value = line.partition(b":")
        if name.lower() == b"content-length":
            length = int(value)
    return None


def _at(path: Path, place: Position) -> dict[str, object]:
    return {
        "textDocument": {"uri": path.as_uri()},
        "position": {"line": place.line, "character": place.character},
    }


def _listed(found: list[Location] | Location | None) -> list[Location]:
    return [found] if isinstance(found, Location) else found or []


def path_of(uri: str) -> Path:
    """The file a ``file:`` URI names."""
    return Path(unquote(urlsplit(uri).path))


def to_server(text: str, line: int, column: int) -> Position:
    """A 1-based line and character offset as a server counts them."""
    units = len(text[:column].encode("utf-16-le")) // 2
    return Position(line=line - 1, character=units)


def from_server(lines: tuple[str, ...], place: Position) -> tuple[int, int]:
    """A server's position as a 1-based line and character offset."""
    if place.line >= len(lines):
        return place.line + 1, 0
    before = lines[place.line].encode("utf-16-le")[: place.character * 2]
    return place.line + 1, len(before.decode("utf-16-le", errors="ignore"))

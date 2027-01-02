"""Read the Function Maps of one checkout for as long as a map of it is open.

One language server answers them all. What was read is kept until a file of the
checkout changes, and then everything is read anew, the server included: it is
told of no edit, so what it holds could be of the text before one.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import override

from pydantic import TypeAdapter

from ..core.commands import RunningCommands, recording_command
from ..core.errors import DashpotError
from .checkout import Checkout, SourceFiles, source_files
from .language import Language, Source
from .links import links_around
from .lsp import LanguageServer
from .model import CodeMapError, FunctionMap, Symbol
from .programs import Choice, server_for

# How many Function Maps are kept, the last ones asked for.
MAX_MAPS = 256
# How long a read that somebody waits for lets the one before it finish its
# question, before the server is stopped to end it.
_PATIENCE = 3.0
# How often a read starts again because files changed under it.
_ATTEMPTS = 3
# The endings of the files at the top of a checkout that hold its settings, which
# can change what a language server answers.
_SETTINGS = frozenset({".toml", ".ini", ".cfg"})


class PutOffError(CodeMapError):
    """A read that stopped for a later one, or for a change to the files."""


# When a file was last written, and how long it is; None for one that is gone.
type _Stamp = tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _Look:
    """The files of a checkout at one moment, to tell whether any has changed."""

    listed: SourceFiles
    stamps: Mapping[Path, _Stamp]


@dataclass(slots=True)
class _Held:
    """What was read of a checkout whose files are still as they were."""

    look: _Look
    checkout: Checkout
    maps: OrderedDict[Symbol, FunctionMap] = field(default_factory=OrderedDict)

    def keep(self, symbol: Symbol, found: FunctionMap) -> None:
        """Hold a map, and let go of the one not asked for the longest."""
        self.maps[symbol] = found
        self.maps.move_to_end(symbol)
        if len(self.maps) > MAX_MAPS:
            self.maps.popitem(last=False)


class _Server(LanguageServer):
    """A language server that asks leave before each question, its first included."""

    def __init__(
        self,
        choice: Choice,
        root: Path,
        *,
        timeout: float,
        settings: Mapping[str, object],
        leave: Callable[[_Server], None],
    ) -> None:
        self._leave = leave
        self.passed_over = choice.passed_over(root)
        program = choice.required(root)
        super().__init__(
            program.server,
            program.command,
            root,
            timeout=timeout,
            path=choice.search_path,
            settings=settings,
        )

    @override
    def _ask[T](
        self, method: str, params: Mapping[str, object], shape: TypeAdapter[T]
    ) -> T:
        self._leave(self)
        return super()._ask(method, params, shape)


class LinkReader:
    """Answers with Function Maps, from any thread and one at a time.

    The server starts with the first read, so a map can open before it is ready.
    One that failed is stopped, and the next read starts another. A read gives
    way, with a ``PutOffError``, to any that is asked for after it. Which server
    may run is decided anew at each start, since trust can be given or taken back
    while a map is open. There is never more than one server, and each way of
    stopping it returns once it has ended.
    """

    def __init__(self, root: Path, language: Language, *, timeout: float) -> None:
        self.root = root
        # The server asked last, or the one that would be the first choice.
        self.server_name = language.servers[0].name
        self.highlighter = language.highlighter
        # How many times files were found changed since the first read.
        self.changes = 0
        self._language = language
        self._timeout = timeout
        # Files asked about by name, which Git may ignore.
        self._named: frozenset[Path] = frozenset()
        # Held by the one read that is going on.
        self._reading = threading.Lock()
        self._held: _Held | None = None
        # All of one name, in order, by one that a map was read of and how many
        # changes had been met: an edit can put one where another was.
        self._namesakes: OrderedDict[tuple[int, Symbol], tuple[Symbol, ...]] = (
            OrderedDict()
        )
        self._server: _Server | None = None
        # Held while a server is being stopped, so that no one goes on before it has.
        self._stopping = threading.Lock()
        # Held while one is being started, which no one else knows of at first.
        self._starting = threading.Lock()
        # The Git commands of a read, which end with it.
        self._commands = RunningCommands()
        # Counts the reads somebody waits for. Any but the last is out of date.
        self._asked = 0
        self._counting = threading.Lock()
        # The count as it was when the read going on began.
        self._turn = 0
        # When the last read ended.
        self._last_read = time.monotonic()
        self._is_closed = False
        self._is_vacated = False

    def check(
        self, path: Path, line: int, choose: Callable[[Language], Choice]
    ) -> None:
        """Refuse a place that no map can be drawn of, before one is opened.

        ``choose`` says which server may be asked, and can ask a person about it
        while there is still a terminal to do so at.
        """
        symbol_at(self._language.read(self.root, path), line)
        self.server_name = choose(self._language).required(self.root).server.name

    def at(self, path: Path, line: int) -> FunctionMap:
        """The map of what is at a line of a file, relative to the checkout."""
        with self._asking():
            self._named |= {path}
            return self._read(lambda checkout: symbol_at(checkout.read(path), line))

    def of(self, symbol: Symbol) -> FunctionMap:
        """The map of a symbol read before, wherever edits have since moved it."""
        with self.together() as read:
            return read(symbol, None)

    @contextmanager
    def together(self) -> Generator[Callable[[Symbol, int | None], FunctionMap]]:
        """Read several maps that were asked for as one, as ``of`` reads each.

        What it gives takes a symbol, and how many ``changes`` there had been when
        its map was read, where that is known: it tells it from others of its name.
        Any later read is asked for after all of them, and ends them all.
        """
        with self._asking():
            yield lambda symbol, since: self._read(
                lambda checkout: self._current(checkout, symbol, since)
            )

    def ahead_of(self, symbol: Symbol) -> FunctionMap:
        """The map of a symbol that nobody has asked for yet.

        It is put off where something is asked for before it is read.
        """
        # Counted before its turn, so that one asked for meanwhile is not missed.
        turn = self._asked
        with self._reading:
            self._turn = turn
            return self._read(lambda checkout: _nearest(checkout, symbol), attempts=1)

    def has_changed(self, path: Path) -> bool:
        """Whether a file is no longer as it was when last looked at for a read."""
        held = self._held
        return held is None or held.look.stamps.get(path) != _stamp(self.root / path)

    def give_up(self) -> None:
        """Let go of what was asked for, as nobody waits for it any more."""
        with self._counting:
            self._asked += 1

    def close(self) -> None:
        """Stop the server, which also ends a read that waits for its answer."""
        self._is_closed = True
        self._end_programs()

    @contextmanager
    def vacated(self) -> Generator[None]:
        """Have no program in the checkout for the block, which may remove it.

        A read meanwhile is put off. One after it starts a server again.
        """
        self._is_vacated = True
        try:
            self._end_programs()
            yield
        finally:
            if not self._is_closed:
                self._commands = RunningCommands()
            self._is_vacated = False

    def stop_if_idle(self, seconds: float) -> None:
        """Stop the server where nothing was read for a time, and keep what was.

        One whose checkout is gone is stopped at once.
        """
        if self._server is None or not self._reading.acquire(blocking=False):
            return
        try:
            is_idle = time.monotonic() - self._last_read >= seconds
            if is_idle or not self.root.is_dir():
                self._stop()
        finally:
            self._reading.release()

    def _end_programs(self) -> None:
        """Stop all that a read has started, and wait for the server to have ended."""
        self._commands.interrupt()
        self._stop()
        # One that was just being started ends as it is about to ask its first
        # question, and another is not started.
        with self._starting:
            self._stop()

    @contextmanager
    def _asking(self) -> Generator[None]:
        """Take the reader for a read somebody waits for; any other gives way."""
        with self._counting:
            self._asked += 1
            turn = self._asked
        if not self._reading.acquire(timeout=_PATIENCE):
            if turn != self._asked:
                # The server may be busy with what was asked for after this.
                raise PutOffError("something else was asked for")
            # The one going on has waited all this time for one answer.
            self._stop()
            self._reading.acquire()
        try:
            self._turn = turn
            yield
        finally:
            self._reading.release()

    def _check_may_run(self) -> None:
        """Stop a read that may start no program."""
        if self._is_closed:
            raise CodeMapError("the map was closed")
        if self._is_vacated:
            raise PutOffError("this checkout is being removed")

    def _check_turn(self) -> None:
        """Stop a read that nobody waits for any more."""
        self._check_may_run()
        if self._turn != self._asked:
            raise PutOffError("something else was asked for")

    def _before_asking(self, server: _Server) -> None:
        """Stop a read before its next question, and know a server by its first."""
        if self._server is not server:
            # Known before it has answered, so that it can be stopped meanwhile.
            self._server = server
            self._check_may_run()
            return
        self._check_turn()

    def _read(
        self, find: Callable[[Checkout], Symbol], *, attempts: int = _ATTEMPTS
    ) -> FunctionMap:
        try:
            # The thread may be a shared one, whose later commands are not this one's.
            return copy_context().run(self._read_here, find, attempts)
        except DashpotError:
            # Git or the server may have been stopped to end this read.
            self._check_may_run()
            raise
        finally:
            self._last_read = time.monotonic()
            if not self.root.is_dir():
                # It went during the read, when no one else could stop the server.
                self._stop()

    def _read_here(
        self, find: Callable[[Checkout], Symbol], attempts: int
    ) -> FunctionMap:
        self._commands.adopt()
        for _ in range(attempts):
            self._check_turn()
            held = self._up_to_date()
            symbol = find(held.checkout)
            found = held.maps.get(symbol)
            if found is None:
                found = self._links_around(held.checkout, symbol)
                if self._look() != held.look:
                    # Some of the answers may be of the text after an edit.
                    continue
            held.keep(symbol, found)
            alike = _namesakes_of(held.checkout, symbol)
            if len(alike) > 1 and symbol in alike:
                self._namesakes[self.changes, symbol] = alike
                if len(self._namesakes) > MAX_MAPS:
                    self._namesakes.popitem(last=False)
            return found
        said = "files of the checkout changed while they were read"
        raise PutOffError(said) if attempts == 1 else CodeMapError(said)

    def _current(self, checkout: Checkout, symbol: Symbol, since: int | None) -> Symbol:
        """A symbol as its file now has it, wherever an edit has moved it.

        It is the same one of as many of its name, where those it had are known
        from ``since``, else the nearest to where it was.
        """
        if since is not None and (before := self._namesakes.get((since, symbol))):
            now = _namesakes_of(checkout, symbol)
            if len(before) == len(now):
                return now[before.index(symbol)]
        return _nearest(checkout, symbol)

    def _links_around(self, checkout: Checkout, symbol: Symbol) -> FunctionMap:
        try:
            server = self._started(checkout)
            return links_around(checkout, server, symbol, server.passed_over)
        except PutOffError:
            # It stopped between two questions, so the server has none left.
            raise
        except BaseException as exc:
            self._stop()
            if isinstance(exc, CodeMapError) and not self._is_closed:
                # The server may have been stopped to end this read.
                self._check_turn()
            raise

    def _up_to_date(self) -> _Held:
        """Drop what is held if any file changed, the server too, and give what is."""
        if not self.root.is_dir():
            # No server is to stay in a directory that is gone.
            self._stop()
            raise CodeMapError("the checkout is gone")
        look = self._look()
        if self._held is not None and self._held.look == look:
            return self._held
        if self._held is not None:
            self._held = None
            self.changes += 1
        self._stop()
        # Every file named is listed, so any of them stands for the rest.
        listed = replace(look.listed, files=look.listed.files | self._named)
        asked_for = next(iter(self._named or listed.files), Path())
        checkout = Checkout(self.root, self._language, listed, asked_for)
        self._held = _Held(look, checkout)
        return self._held

    def _look(self) -> _Look:
        listed = source_files(self.root, self._language, self._timeout)
        paths = {*listed.files, *self._named}
        with suppress(OSError):
            paths |= {
                Path(one.name) for one in self.root.iterdir() if one.suffix in _SETTINGS
            }
        return _Look(listed, {path: _stamp(self.root / path) for path in paths})

    def _started(self, checkout: Checkout) -> _Server:
        if self._server is not None:
            return self._server
        choice = server_for(self.root, self._language, self._timeout)
        program = choice.required(self.root)
        self.server_name = program.server.name
        directories = {one.parent for one in checkout.files}
        with self._starting:
            self._check_may_run()
            # The span is of its start alone: it ends on no one thread.
            with recording_command(program.command):
                return _Server(
                    choice,
                    self.root,
                    timeout=self._timeout,
                    settings=self._language.settings(program.server.name, directories),
                    leave=self._before_asking,
                )

    def _stop(self) -> None:
        with self._stopping:
            server = self._server
            if server is not None:
                server.stop()
                # A read may have started another meanwhile.
                if self._server is server:
                    self._server = None


def _stamp(path: Path) -> _Stamp:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def symbol_at(source: Source, line: int) -> Symbol:
    """What a map of a line is of, or a refusal where that is no Symbol with one."""
    found = source.symbol_at(line)
    if found.kind == "module":
        place = f"{found.path.as_posix()}:{line}"
        raise CodeMapError(f"no function, class or value at {place}")
    return found


def _named_as(checkout: Checkout, symbol: Symbol) -> list[Symbol]:
    """Every symbol that its file now has of its name."""
    source = checkout.source(symbol.path) or checkout.read(symbol.path)
    every = {*source.symbols, *source.set_on_self.values()}
    return [one for one in every if one.name == symbol.name]


def _namesakes_of(checkout: Checkout, symbol: Symbol) -> tuple[Symbol, ...]:
    """Those of its name and kind that its file now has, in order."""
    alike = [one for one in _named_as(checkout, symbol) if one.kind == symbol.kind]
    return tuple(sorted(alike, key=lambda one: (one.name_line, one.column)))


def _nearest(checkout: Checkout, symbol: Symbol) -> Symbol:
    """The one of its name that is now nearest to where a symbol was."""
    named = _named_as(checkout, symbol)
    if not named:
        raise CodeMapError(f"{symbol.name} is no longer in {symbol.path.as_posix()}")
    return min(
        named,
        key=lambda one: (
            one.kind != symbol.kind,
            abs(one.name_line - symbol.name_line),
            one.name_line,
            one.column,
        ),
    )

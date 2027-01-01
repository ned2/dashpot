"""Run one external command to completion through a replaceable runner.

Every command is timed as a ``command`` span of the Event Log in reach,
named by its program and subcommand and never its arguments. The span fails
only when the command could not be run; a non-zero exit is an answer the
caller reads, unless the caller says otherwise with
:func:`nonzero_exit_fails`. Output is read as UTF-8, and a byte that is not
UTF-8 is replaced rather than failing the command.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Literal

from .errors import DashpotError
from .event_log import Span, recorded_span
from .runtime_events import CommandAttributes, span_attributes

if TYPE_CHECKING:
    from concurrent.futures import ThreadPoolExecutor

# What tells Git which Repository, checkout or index to use, over the directory
# it runs in. Git sets some of them itself for a hook, an alias or a
# ``rebase --exec``, in a linked Worktree above all, so a Dashpot started from
# one inherits them. The list names each, rather than every ``GIT_*`` or all
# that ``git rev-parse --local-env-vars`` prints: each of those also holds
# settings a person's login can depend on, such as ``GIT_CONFIG_COUNT``, which
# still apply (ADR 0280).
REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_ATTR_SOURCE",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REFERENCE_BACKEND",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)

# Why a command could not run, as its span records it.
CommandFailure = Literal[
    "command-not-found",
    "command-directory-missing",
    "command-timed-out",
    "command-interrupted",
    "command-not-started",
]

# How long a command told to stop has to stop on its own — Git removing its
# lock files and temporary packs — before whatever is left of it is killed.
STOP_GRACE = 2.0

# How long after its start a command that may be renewing a GitHub login, and
# whose own timeout has passed, is asked to stop (ADR 0224). A renewal takes
# seconds; one still unanswered by then is unlikely to end by waiting on.
LOGIN_RENEWAL_TIME = 120.0

# How often the commands left running are looked at, and how long until one is
# asked again to stop: a ``gh`` that is renewing drops the request.
_LEFT_CHECK = 0.5
_LEFT_ASK_AGAIN = 30.0

# How many commands may be left running before no other that may renew a login
# is started. One Project's GitHub refresh asks four queries, so a few refreshes
# in a row reach it when nothing answers.
MAX_LEFT_RUNNING = 8

# How soon a command that is not signalled notices the dashboard's exit.
_EXIT_CHECK = 0.1


class CommandError(DashpotError):
    """A command that could not run at all.

    Its binary or its working directory is missing, it timed out, it was
    interrupted, or too many earlier ones were left running.

    ``code`` names which, when the runner knows it, so a Runtime Event can
    record the failure without its message.
    """

    def __init__(self, message: str, *, code: CommandFailure | None = None) -> None:
        super().__init__(message)
        self.code: CommandFailure | None = code


@dataclass(frozen=True, slots=True)
class CommandResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str


# A runner answers with the command's result, or raises ``CommandError`` (or
# ``OSError``) when the command could not run at all.
CommandRunner = Callable[[Sequence[str], Path, float], CommandResult]


@dataclass(frozen=True, slots=True)
class AwaitedCommand:
    """A named mutation's command, which runs to completion through an exit."""

    # Its program and subcommand, never its arguments.
    name: str
    timeout: float


class RunningCommands:
    """The interruptible commands running on the threads that adopted this registry.

    A pool thread blocked in a command cannot be cancelled, and interpreter
    exit joins every pool thread, so the dashboard's exit would otherwise
    wait for whatever ``git`` or ``gh`` was mid-flight. Interrupting the
    command releases the thread; the command's caller sees a
    :class:`CommandError`, never a result. A command in its own session is
    interrupted as its whole process group, as a timed-out one is stopped,
    so a helper it started stops with it. An observation that runs several
    commands in turn would start its next one as soon as the current one
    stopped, so an interruption also closes the registry for good: every
    later command on an adopted thread is refused before it starts. The
    dashboard owns one registry and its pools adopt it, so a command run
    on any other thread — a one-shot ``dashpot`` command, a test — is
    never registered. A command that may be renewing a GitHub login is never
    signalled from here: its own runner sees that the registry closed, and
    leaves it running.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Each running command, and whether it leads a process group of
        # its own, which an interruption then signals as a whole.
        self._running: dict[subprocess.Popen[bytes], bool] = {}
        self._interrupted: set[subprocess.Popen[bytes]] = set()
        # The commands that run to completion through an exit.
        self._awaited: dict[subprocess.Popen[bytes], AwaitedCommand] = {}
        self._closed = False

    def __len__(self) -> int:
        with self._lock:
            return len(self._running)

    @property
    def closed(self) -> bool:
        """Whether :meth:`interrupt` has run, after which no command starts."""
        with self._lock:
            return self._closed

    def adopt(self) -> None:
        """Register the interruptible commands of the calling thread here."""
        _adopted.set(self)

    def pool(self, *, max_workers: int, thread_name_prefix: str) -> ThreadPoolExecutor:
        """A thread pool whose every thread adopts this registry."""
        # A hook or ordinary command has no pool, and this import brings in
        # ``logging``.
        from concurrent.futures import ThreadPoolExecutor

        return ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix=thread_name_prefix,
            initializer=self.adopt,
        )

    @contextmanager
    def holding(
        self, process: subprocess.Popen[bytes], *, group: bool
    ) -> Generator[None]:
        """Hold ``process`` as running for the block, whatever ends it.

        ``group`` says the command runs in its own session, so it leads a
        process group of its own that an interruption signals whole. A
        process that registers after the registry closed — started between
        its caller's check and the interruption — is stopped here, so no
        command slips past an interruption unsignalled.
        """
        with self._lock:
            self._running[process] = group
            late = self._closed
            if late:
                self._interrupted.add(process)
        if late:
            _signal(process, signal.SIGTERM, group=group)
        try:
            yield
        finally:
            with self._lock:
                self._running.pop(process, None)
                self._interrupted.discard(process)

    @contextmanager
    def awaiting(
        self, process: subprocess.Popen[bytes], command: AwaitedCommand
    ) -> Generator[None]:
        """Hold ``process`` for the block as one an exit waits for."""
        with self._lock:
            self._awaited[process] = command
        try:
            yield
        finally:
            with self._lock:
                del self._awaited[process]

    def awaited(self) -> tuple[AwaitedCommand, ...]:
        """The running commands that hold up the dashboard's exit."""
        with self._lock:
            return tuple(self._awaited.values())

    def interrupted(self, process: subprocess.Popen[bytes]) -> bool:
        """Whether ``process`` was told to stop by :meth:`interrupt`."""
        with self._lock:
            return process in self._interrupted

    def interrupt(self) -> int:
        """Close the registry and tell every running command to stop, without waiting.

        The signal is a termination request rather than a kill so Git can
        remove its lock files on the way out. It goes through the path a
        timeout's stop takes: a command in its own session is signalled as
        its whole process group, so the helpers it started — an SSH
        transport, ``index-pack``, a hook — are asked to stop too, while a
        command sharing Dashpot's group is signalled alone. The count is of
        the commands interrupted. One that exited on its own in the meantime
        has answered, and is neither counted nor reported interrupted; but
        in its own session a helper it started may still hold its output
        open, and with it the runner's thread, so its group is still asked
        to stop.
        """
        with self._lock:
            self._closed = True
            processes = list(self._running.items())
        interrupted = 0
        for process, group in processes:
            # Read without reaping, which is left to the command's runner. A
            # reap landing between this read and the signal is a window as
            # narrow as ``Popen.send_signal``'s own.
            state = _exit_state(process)
            if state == "reaped" or (state == "exited" and not group):
                continue
            with self._lock:
                # Let go by its runner since the snapshot: ended, not stopped.
                if process not in self._running:
                    continue
                if state == "running":
                    self._interrupted.add(process)
            _signal(process, signal.SIGTERM, group=group)
            if state == "running":
                interrupted += 1
        return interrupted


# The registry a thread's interruptible commands belong to, set by the pool
# that started the thread. A context variable rather than a thread-local so a
# thread that fans out can copy it into the threads it starts, which are as
# much the dashboard's as their parent; no thread fans out today.
_adopted: ContextVar[RunningCommands | None] = ContextVar(
    "dashpot_running_commands", default=None
)


def adopted_commands() -> RunningCommands | None:
    """The registry the calling thread's interruptible commands belong to, if any."""
    return _adopted.get()


def start_pool(
    running: RunningCommands | None, *, max_workers: int, thread_name_prefix: str
) -> ThreadPoolExecutor:
    """A thread pool whose threads adopt ``running``, or adopt nothing without one."""
    if running is None:
        from concurrent.futures import ThreadPoolExecutor

        return ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix=thread_name_prefix
        )
    return running.pool(max_workers=max_workers, thread_name_prefix=thread_name_prefix)


# Git commands whose first word names a group and whose second the subcommand.
_GIT_GROUPS = frozenset({"worktree", "remote", "stash", "submodule"})
_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
_GRAPHQL_OPERATION = re.compile(r"^\s*(?:query|mutation)\s+([A-Za-z_][A-Za-z0-9_]*)")

# The error class a non-zero exit fails a command's span with, while the
# calling code reads one as a failure rather than an answer.
_nonzero_exit_failure: ContextVar[tuple[str, frozenset[int]] | None] = ContextVar(
    "dashpot_nonzero_exit_failure", default=None
)


@contextmanager
def nonzero_exit_fails(
    error: type[Exception], *, answers: Iterable[int] = ()
) -> Generator[None]:
    """Fail the span of a command run in the block that exits non-zero, by ``error``.

    For a caller that treats a non-zero exit as a failure rather than an
    answer — ``Git.text`` raising ``GitError`` — so the command's span says
    so, by the error's class and never its message. ``answers`` are the
    non-zero exits the caller still reads as answers, such as
    ``merge-tree``'s 1 for a conflict.
    """
    token = _nonzero_exit_failure.set((error.__name__, frozenset(answers)))
    try:
        yield
    finally:
        _nonzero_exit_failure.reset(token)


def command_words(args: Sequence[str]) -> tuple[str, str | None]:
    """The program and subcommand a command is recorded by, never its arguments.

    Git and tmux name their subcommand first (``worktree add`` for Git's
    groups); ``gh api graphql`` adds the operation its query names. Any other
    program — ``ps``, a configured launcher — is recorded by its name alone,
    since what follows it is arguments.
    """
    program = PurePath(args[0]).name if args else ""
    rest = list(args[1:])
    words: list[str] = []
    if program in ("git", "tmux", "gh") and rest and _WORD.match(rest[0]):
        words.append(rest[0])
        if program == "git" and rest[0] in _GIT_GROUPS and len(rest) > 1:
            if _WORD.match(rest[1]):
                words.append(rest[1])
        elif program == "gh" and rest[:2] == ["api", "graphql"]:
            words.append("graphql")
            operation = graphql_operation(rest)
            if operation is not None:
                words.append(operation)
    return program, " ".join(words) or None


def graphql_operation(args: Sequence[str]) -> str | None:
    """The operation name the ``query=`` argument of a ``gh api graphql`` declares."""
    for arg in args:
        if arg.startswith("query="):
            return operation_name(arg.removeprefix("query="))
    return None


def operation_name(query: str) -> str | None:
    """The name a GraphQL document gives its operation, if it names one."""
    found = _GRAPHQL_OPERATION.match(query)
    return None if found is None else str(found.group(1))


@dataclass(frozen=True, slots=True)
class CommandRecord:
    """The span of one command as it runs, for its runner to say how it ended."""

    span: Span | None
    program: str
    subcommand: str | None

    def exited(self, returncode: int) -> None:
        """Record the exit status; a non-zero one fails the span only where the caller said."""
        if self.span is None:
            return
        attributes = span_attributes(
            CommandAttributes,
            program=self.program,
            subcommand=self.subcommand,
            exit_code=returncode,
        )
        if attributes is not None:
            self.span.set_attributes(attributes)
        failure = _nonzero_exit_failure.get()
        if returncode != 0 and failure is not None:
            error, answers = failure
            if returncode not in answers:
                self.span.fail(error)

    def could_not_run(self, error: BaseException) -> None:
        """Fail the span: the command could not start, timed out, or was interrupted.

        A runner that catches the failure itself says so here; one that
        lets it leave the block needs not.
        """
        if self.span is None:
            return
        if isinstance(error, FileNotFoundError):
            self.span.fail("command-not-found")
        elif isinstance(error, subprocess.TimeoutExpired):
            self.span.fail("command-timed-out")
        else:
            self.span.fail(error)


@contextmanager
def recording_command(args: Sequence[str]) -> Generator[CommandRecord]:
    """Time one command as a ``command`` span, written at ``full``.

    An exception leaving the block fails the span by its code, errno or
    class, so a failure is recorded, like every Runtime Event, without its
    message.
    """
    program, subcommand = command_words(args)
    attributes = span_attributes(
        CommandAttributes, program=program, subcommand=subcommand
    )
    with recorded_span("command", attributes=attributes) as span:
        record = CommandRecord(span, program, subcommand)
        try:
            yield record
        except BaseException as exc:
            if span is not None and not span.failed:
                span.fail(exc)
            raise


def inherited_environment() -> dict[str, str]:
    """This process's environment, without what would choose a Repository for Git.

    A program started with it reads the Repository of the directory it runs in.
    """
    return {
        name: value
        for name, value in os.environ.items()
        if name not in REPOSITORY_VARIABLES
    }


def run_command(
    args: Sequence[str],
    cwd: Path,
    timeout: float,
    *,
    environment: Mapping[str, str] | None = None,
    non_interactive: bool = False,
    interruptible: bool = True,
    may_renew_login: bool = False,
) -> CommandResult:
    """Run one command to completion with its output captured.

    The command gets :func:`inherited_environment`, so its directory decides
    which Repository Git uses. ``environment`` is added after that, so a value
    given here reaches the command, one of :data:`REPOSITORY_VARIABLES`
    included. A ``non_interactive`` command gets no stdin and its own session,
    so neither it nor a helper it starts (an SSH passphrase prompt, say) can
    open the controlling terminal and take over the screen; it fails or times
    out instead. An ``interruptible`` command — every observation and query — is
    held by the registry the calling thread adopted, when it adopted one, so the
    dashboard's exit can ask it to stop; a mutation opts out and runs to
    completion. A command that outlives ``timeout`` is stopped — asked first,
    then killed. Either way a command in its own session is signalled with every
    helper it started.

    A command that ``may_renew_login`` — ``gh``, or a Git command that may ask
    ``gh`` for a login — is never killed, and always gets its own session. A
    timeout or an exit fails it for the caller at once, while the command
    itself may run on, as :func:`_leave_running` says. None is started while
    :data:`MAX_LEFT_RUNNING` others do.
    """
    with recording_command(args) as record:
        result = _run_command(
            args,
            cwd,
            timeout,
            environment=environment,
            non_interactive=non_interactive,
            interruptible=interruptible,
            may_renew_login=may_renew_login,
        )
        record.exited(result.returncode)
    return result


def _run_command(
    args: Sequence[str],
    cwd: Path,
    timeout: float,
    *,
    environment: Mapping[str, str] | None,
    non_interactive: bool,
    interruptible: bool,
    may_renew_login: bool,
) -> CommandResult:
    adopted = adopted_commands()
    registry = adopted if interruptible else None
    interrupted = f"command interrupted at shutdown: {args[0]}"
    if registry is not None and registry.closed:
        raise CommandError(interrupted, code="command-interrupted")
    if may_renew_login:
        non_interactive = True
        left_running.refuse_beyond_limit(args)
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            list(args),
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**inherited_environment(), **(environment or {})},
            stdin=subprocess.DEVNULL if non_interactive else None,
            start_new_session=non_interactive,
        )
    except FileNotFoundError as exc:
        # The child names what it could not find: the working directory when
        # its ``chdir`` failed, the program when its ``exec`` did.
        if exc.filename in (cwd, os.fspath(cwd)):
            raise CommandError(
                f"working directory does not exist: {cwd}",
                code="command-directory-missing",
            ) from exc
        raise CommandError(
            f"command not found: {args[0]}", code="command-not-found"
        ) from exc
    held: AbstractContextManager[None] = nullcontext()
    if adopted is not None and not interruptible:
        name = " ".join(filter(None, command_words(args)))
        held = adopted.awaiting(process, AwaitedCommand(name, timeout))
    elif registry is not None and not may_renew_login:
        held = registry.holding(process, group=non_interactive)
    if may_renew_login:
        with held:
            stdout, stderr = _output_or_leave(
                process, args[0], timeout, started=started, registry=registry
            )
        return CommandResult(
            list(args), process.returncode, _decoded(stdout), _decoded(stderr)
        )
    with process, held:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            stop_command(process, group=non_interactive)
            raise CommandError(
                f"command timed out after {timeout:g}s: {args[0]}",
                code="command-timed-out",
            ) from exc
        except BaseException:
            # As ``subprocess.run`` does: a child in its own session never
            # saw the terminal's interrupt, so it is not left to finish.
            stop_command(process, group=non_interactive)
            raise
        if registry is not None and registry.interrupted(process):
            raise CommandError(interrupted, code="command-interrupted")
    return CommandResult(
        list(args), process.returncode, _decoded(stdout), _decoded(stderr)
    )


def _output_or_leave(
    process: subprocess.Popen[bytes],
    program: str,
    timeout: float,
    *,
    started: float,
    registry: RunningCommands | None,
) -> tuple[bytes, bytes]:
    """The output of a command that may renew a login, or its failure, killing nothing.

    The registry cannot release this thread by signalling the command, so the
    thread looks for the registry's closing while it waits.
    """
    deadline = started + timeout
    while True:
        remaining = max(deadline - time.monotonic(), 0)
        wait = remaining if registry is None else min(remaining, _EXIT_CHECK)
        try:
            return process.communicate(timeout=wait)
        except subprocess.TimeoutExpired as exc:
            if registry is not None and registry.closed:
                _leave_running(process, program, started=started)
                raise CommandError(
                    f"command interrupted at shutdown: {program}",
                    code="command-interrupted",
                ) from None
            if time.monotonic() < deadline:
                continue
            runs_on = _leave_running(process, program, started=started)
            raise CommandError(
                f"command timed out after {timeout:g}s: {program}"
                + ("; it is still running and may yet finish" if runs_on else ""),
                code="command-timed-out",
            ) from exc
        except BaseException:
            _leave_running(process, program, started=started)
            raise


def _leave_running(
    process: subprocess.Popen[bytes], program: str, *, started: float
) -> bool:
    """Stop waiting for a command that may be renewing a login; whether it runs on.

    It is never killed. Before :data:`LOGIN_RENEWAL_TIME` a ``gh`` is not
    signalled at all, since one older than 2.108.0 dies of a termination
    request in the middle of a renewal. A Git command is asked to stop, but
    alone: a ``gh`` it started then finishes its renewal, and ends for want of
    a reader. After that time the whole group is asked.

    Its output is closed, so a command that runs on ends when it next writes;
    ``gh`` answers only once a renewal is stored. One that runs on is kept to
    be reaped, and asked to stop when its time comes. So is a group whose Git
    command ended before a helper it started.
    """
    overdue = time.monotonic() - started >= LOGIN_RENEWAL_TIME
    # Nothing is sent for a command already reaped, though a helper may live on.
    group_asked = overdue and process.returncode is None
    if overdue or PurePath(program).name != "gh":
        _signal(process, signal.SIGTERM, group=overdue)
        await_exit_unreaped(process, STOP_GRACE)
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            stream.close()
    runs_on = process.poll() is None
    if runs_on or _group_runs(process):
        left_running.add(process, started=started, group_asked=group_asked)
    return runs_on


def _group_runs(process: subprocess.Popen[bytes]) -> bool:
    """Whether any of the group that ``process`` led, itself aside, still runs.

    Only for a command that is reaped and had its own session. The system gives
    its pid to no other process while the group has a member. Another group could
    be taken for it only if the last member ended, and that very pid was given
    out again, between two looks: possible, but very unlikely.
    """
    try:
        os.killpg(process.pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return not _only_zombies(process.pid)


def _only_zombies(group: int) -> bool:
    """Whether every process of ``group`` has ended and only waits to be reaped.

    Linux accepts a signal for such a group, and a container whose first
    process reaps no orphans keeps one for good. Where there is no ``/proc`` to
    tell, as on macOS, the signal is refused instead.
    """
    states: list[str] = []
    for path in Path("/proc").glob("[0-9]*/stat"):
        # A process can end between being listed and being read.
        with suppress(OSError, ValueError):
            # The program's name comes before these, and may hold anything.
            state, _parent, its_group = (
                path.read_text(errors="replace").rpartition(")")[2].split()[:3]
            )
            if its_group == str(group):
                states.append(state)
    return bool(states) and all(state in "ZX" for state in states)


class LeftRunning:
    """The commands left running, each reaped when it ends and asked to stop when overdue.

    One daemon thread looks after them while there are any. It holds up no
    exit: a command still running then is left to end on its own.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Each command, and when it is next asked to stop.
        self._ask_at: dict[subprocess.Popen[bytes], float] = {}
        self._watching = False

    def __len__(self) -> int:
        with self._lock:
            return len(self._ask_at)

    def refuse_beyond_limit(self, args: Sequence[str]) -> None:
        """Refuse to start ``args`` while as many as may be are still running."""
        # Looked at here too, so the refusals end even if no thread could be
        # started to look after them.
        with self._lock:
            self._look()
            left = len(self._ask_at)
        if left >= MAX_LEFT_RUNNING:
            raise CommandError(
                f"command not started: {args[0]}; {left} earlier commands timed "
                "out and are still running, and Dashpot does not kill them "
                "because one may be renewing a GitHub login",
                code="command-not-started",
            )

    def add(
        self, process: subprocess.Popen[bytes], *, started: float, group_asked: bool
    ) -> None:
        """Look after ``process`` until it ends.

        ``group_asked`` says its whole group was already asked to stop, which
        then has the usual pause before it is asked again. The caller says so,
        since the clock cannot: the time may have passed after the caller chose
        not to ask. A group not yet asked is asked as soon as it is overdue.
        """
        ask_at = (
            time.monotonic() + _LEFT_ASK_AGAIN
            if group_asked
            else started + LOGIN_RENEWAL_TIME
        )
        with self._lock:
            self._ask_at[process] = ask_at
            if self._watching:
                return
            self._watching = True
        try:
            threading.Thread(
                target=self._watch, name="dashpot-left-running", daemon=True
            ).start()
        except RuntimeError:
            # No thread to be had, which must not hide the caller's own
            # failure. The next command left running tries again.
            with self._lock:
                self._watching = False

    def _watch(self) -> None:
        while self._check():
            time.sleep(_LEFT_CHECK)

    def _check(self) -> bool:
        """Look once, and say whether any is left to watch."""
        with self._lock:
            self._look()
            self._watching = bool(self._ask_at)
            return self._watching

    def _look(self) -> None:
        """Reap what ended and ask what is overdue to stop, with the lock held."""
        now = time.monotonic()
        for process, ask_at in list(self._ask_at.items()):
            if process.poll() is not None and not _group_runs(process):
                del self._ask_at[process]
            elif now >= ask_at:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGTERM)
                self._ask_at[process] = now + _LEFT_ASK_AGAIN


# This process's own: what one refresh left running, the next must see.
left_running = LeftRunning()


def _decoded(output: bytes) -> str:
    """Read a command's output as UTF-8, replacing what is not.

    Git writes ref names and paths as the bytes it stores, which need not be
    UTF-8; a strict decode would fail the whole command over one name. The
    replacement character keeps every other value intact. A replaced name
    all but never resolves, so a later command given it fails rather than
    acting on something else: a Cleanup preview, for one, blocks such a
    Branch because its integration cannot be read.
    """
    return output.decode("utf-8", errors="replace")


def stop_command(process: subprocess.Popen[bytes], *, group: bool) -> None:
    """Stop a command that is not to finish: ask it to, then kill what is left.

    The termination request comes first so Git removes its lock files on the
    way out; what is left is killed once the command has stopped, or after
    :data:`STOP_GRACE` if it has not. A command in its own session
    (``group``) leads its own process group, and the whole group is
    signalled, so a helper it started — an SSH transport, ``index-pack``, a
    hook — stops with it rather than running on orphaned, even one that
    outlives a leader which stopped when asked.
    """
    _signal(process, signal.SIGTERM, group=group)
    if group:
        # The leader is left unreaped through the grace, so its pid, and
        # with it the group's id, still names this group when it is killed.
        await_exit_unreaped(process, STOP_GRACE)
        _signal(process, signal.SIGKILL, group=True)
        process.wait()
        return
    try:
        process.wait(timeout=STOP_GRACE)
    except subprocess.TimeoutExpired:
        _signal(process, signal.SIGKILL, group=False)
        process.wait()


def await_exit_unreaped(process: subprocess.Popen[bytes], grace: float) -> None:
    """Wait up to ``grace`` for ``process`` to exit, without reaping it."""
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if _exit_state(process) != "running":
            return
        time.sleep(0.01)


def _exit_state(
    process: subprocess.Popen[bytes],
) -> Literal["running", "exited", "reaped"]:
    """How far ``process`` has ended: running, exited unreaped, or reaped.

    It is read without reaping. A reaped command's pid, and with it its
    group's id, may already name another process, so it is never
    signalled; an exited one that is not yet reaped still holds both.
    """
    if process.returncode is not None:
        return "reaped"
    try:
        exited = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        # Reaped behind its ``Popen``, which has not recorded the exit.
        return "reaped"
    return "running" if exited is None else "exited"


def _signal(
    process: subprocess.Popen[bytes], signum: signal.Signals, *, group: bool
) -> None:
    """Send ``signum`` to the command, or to its process group with ``group``."""
    # Once reaped, the command's pid, and with it its group's id, may already
    # name another process; an unreaped one holds both.
    if process.returncode is not None:
        return
    if not group:
        process.send_signal(signum)
        return
    # A group left with only its unreaped leader has nothing to signal: Linux
    # accepts the signal for the zombie, macOS refuses it as not permitted.
    # A group already gone answers that it is.
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signum)

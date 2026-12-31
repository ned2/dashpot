"""Observe host processes, harness ancestry, and PID-namespace isolation."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from ..core.commands import recording_command
from ..core.harness_names import Harness
from ..core.pydantic import PublishedModel
from .harnesses import ADAPTERS

ProcessKey = tuple[int, str]
# A recorded process id is one ``kill`` can be asked about: a positive C
# ``pid_t``. A record naming any other is malformed rather than a reason for
# a probe to raise.
ProcessId = Annotated[int, Field(gt=0, lt=2**31)]
# Whether the process holding a Worktree lock is still running: the answer the
# process adapter gives the Git observation of a lock Git reports.
# A process is live, gone, or could not be observed; unknown is never evidence
# that it ended.
ProcessLiveness = Literal["live", "gone", "unknown"]


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    """One host process as the ``ps`` probe observed it.

    ``pid_namespace`` names the PID namespace its ``pid`` was observed in:
    the probing command's own, for a process this command observed, and the
    recorded one for a process read back from a record. It is ``None`` where
    that is not known.
    """

    pid: int
    parent_pid: int
    command: str
    started_at: str
    arguments: str | None = None
    pid_namespace: str | None = None

    @property
    def key(self) -> ProcessKey:
        return self.pid, self.started_at

    def as_record(self) -> dict[str, Any]:
        return SessionProcessRecord.of(self).model_dump(by_alias=True)


class SessionProcessRecord(PublishedModel):
    """A hook record's ``sessionProcess``: the identity the hook published.

    ``pid_namespace`` is the PID namespace the hook observed the process in,
    absent from a record written before it was kept, or where the host
    cannot name one.
    """

    pid: ProcessId
    parent_pid: int
    command: str
    started_at: str
    arguments: str | None = None
    pid_namespace: str | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_fields(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        # The persisted shape omits ``arguments`` and ``pidNamespace``
        # rather than writing null.
        record: dict[str, Any] = handler(self)
        if not self.arguments:
            record.pop("arguments", None)
        if self.pid_namespace is None:
            record.pop("pidNamespace", None)
        return record

    @classmethod
    def of(cls, identity: ProcessIdentity) -> SessionProcessRecord:
        return cls(
            pid=identity.pid,
            parent_pid=identity.parent_pid,
            command=identity.command,
            started_at=identity.started_at,
            arguments=identity.arguments or None,
            pid_namespace=identity.pid_namespace,
        )

    @property
    def identity(self) -> ProcessIdentity:
        return ProcessIdentity(
            self.pid,
            self.parent_pid,
            self.command,
            self.started_at,
            self.arguments,
            self.pid_namespace,
        )


@dataclass(frozen=True, slots=True)
class ProcessPresent:
    """A host process with this identity is running."""

    identity: ProcessIdentity


@dataclass(frozen=True, slots=True)
class ProcessAbsent:
    """The host authoritatively reports no process with this PID."""

    pid: int


@dataclass(frozen=True, slots=True)
class ProcessUnobservable:
    """The process could not be observed; nothing is known about its state.

    ``reason`` is one of ``isolated-namespace``, ``ps-unavailable``,
    ``ps-timeout``, ``ps-failed``, ``ps-unparseable``, ``kill-failed``, or
    ``isolated-terminal``, for a process whose terminal is not shown to be
    the one this command knows by that name, as in a container.
    ``isolated-namespace`` says the process was recorded in another PID
    namespace than this command's, or, for a process recorded without one,
    that this command runs where processes outside its namespace are hidden.
    """

    pid: int
    reason: str


ProcessObservation = ProcessPresent | ProcessAbsent | ProcessUnobservable
ProcessLookup = Callable[[int], ProcessObservation]


@dataclass(frozen=True, slots=True)
class ProcessTerminal:
    """The controlling terminal of the process that started at ``started_at``.

    ``path`` is the terminal's device path, or ``None`` for a process that
    has none. ``foreground`` says whether the process is in the terminal's
    foreground process group, which one stopped by job control is not.
    """

    started_at: str
    path: str | None
    foreground: bool


# ``None`` when no process has the PID.
TerminalLookup = Callable[[int], ProcessTerminal | ProcessUnobservable | None]


def process_liveness(
    observed: ProcessObservation,
) -> tuple[ProcessLiveness, str | None]:
    """Read an observation as live, gone, or unknown with the adapter's reason."""
    if isinstance(observed, ProcessAbsent):
        return "gone", None
    if isinstance(observed, ProcessUnobservable):
        return "unknown", observed.reason
    return "live", None


def lock_holder_probe(pid: int, lookup: ProcessLookup | None = None) -> ProcessLiveness:
    """Answer a Worktree lock's question about its holder, by default with the host probe.

    Observation's Worktrees pane, a Cleanup preview, and ``worktree check``
    each ask it, the last two with the process lookup they were given, so
    all three agree about one lock.
    """
    liveness, _reason = process_liveness((lookup or host_process_lookup)(pid))
    return liveness


def host_process_lookup(pid: int) -> ProcessObservation:
    """Observe one host process whose PID namespace is not known.

    Such a PID may name a process outside this command's PID namespace, so
    inside a sandbox or container, where those are hidden, it is never
    probed: probing it here could only find PID reuse. Anywhere else it is
    observed as ``local_process_lookup`` observes it.
    """
    if process_namespace_is_isolated():
        return ProcessUnobservable(pid, "isolated-namespace")
    return local_process_lookup(pid)


@dataclass(frozen=True, slots=True)
class _Observed:
    """What the host has been asked inside one ``one_process_observation``."""

    # By pid, as ``local_process_lookup`` observes a process.
    processes: dict[int, ProcessObservation]
    # By pid, as ``host_process_identities`` does, without its arguments.
    identities: dict[int, ProcessObservation]


_OBSERVED: ContextVar[_Observed | None] = ContextVar("observed_processes", default=None)


@contextmanager
def one_process_observation() -> Generator[None]:
    """Observe each process once while one question is answered, however often it is asked.

    Answering a question about one moment reads the same Host Process
    several times, and each reading starts ``ps`` twice. This is for a
    question that ends with the command asking it, never for a recurring
    observation, which has to see a process exit.
    """
    if _OBSERVED.get() is not None:
        yield
        return
    observing = _OBSERVED.set(_Observed({}, {}))
    try:
        yield
    finally:
        _OBSERVED.reset(observing)


def local_process_lookup(pid: int) -> ProcessObservation:
    """Observe one process of this command's own PID namespace with ``kill -0`` and ``ps``.

    Absent is reported only when the host itself says no such process exists.
    Every failure to observe is reported as unobservable with its reason, so a
    broken probe is never mistaken for an exited process. Inside
    ``one_process_observation`` a process already observed is not observed
    again.
    """
    observed = _OBSERVED.get()
    if observed is None:
        return _observe_local_process(pid)
    if pid not in observed.processes:
        observed.processes[pid] = _observe_local_process(pid)
    return observed.processes[pid]


def _observe_local_process(pid: int) -> ProcessObservation:
    presence = _host_process_presence(pid)
    if presence is not None:
        return presence
    # ``comm`` and ``args`` are each free-form, so neither can delimit the
    # other. Harness identification needs both; liveness needs only identity.
    identity_output = _ps_column_output(pid, ("pid", "ppid", "lstart", "comm"))
    if isinstance(identity_output, ProcessUnobservable):
        return identity_output
    observed = _ps_identity(pid, identity_output)
    if not isinstance(observed, ProcessPresent):
        return observed
    arguments_output = _ps_column_output(pid, ("args",))
    if isinstance(arguments_output, ProcessUnobservable):
        return arguments_output
    identity = observed.identity
    return ProcessPresent(
        ProcessIdentity(
            identity.pid,
            identity.parent_pid,
            identity.command,
            identity.started_at,
            arguments_output.strip() or None,
            identity.pid_namespace,
        )
    )


def _host_process_presence(pid: int) -> ProcessAbsent | ProcessUnobservable | None:
    """Reject an absent PID, or a presence probe that failed."""
    if pid <= 0:
        return ProcessAbsent(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return ProcessAbsent(pid)
    except PermissionError:
        pass  # The process exists; it belongs to another user.
    except (OSError, OverflowError):
        # A PID beyond ``pid_t``, which only a malformed record can name,
        # overflows rather than failing as a system call.
        return ProcessUnobservable(pid, "kill-failed")
    return None


def _ps_identity(pid: int, output: str) -> ProcessObservation:
    """Read fixed identity columns before the free-form, possibly spaced comm."""
    fields = output.strip().split(maxsplit=7)
    if len(fields) < 8:
        return ProcessUnobservable(pid, "ps-unparseable")
    try:
        if int(fields[0]) != pid:
            return ProcessUnobservable(pid, "ps-unparseable")
        identity = ProcessIdentity(
            int(fields[0]),
            int(fields[1]),
            fields[7],
            " ".join(fields[2:7]),
            pid_namespace=pid_namespace(),
        )
    except ValueError:
        return ProcessUnobservable(pid, "ps-unparseable")
    return ProcessPresent(identity)


def host_process_identities(pids: Iterable[int]) -> dict[int, ProcessObservation]:
    """Observe liveness identities of this PID namespace in one portable ps call.

    The identities are read without arguments, as ``local_process_lookup``
    would observe each PID; the caller decides which PIDs this namespace
    may observe at all.

    Start times have exactly the single-process probe's representation. Only
    kill-0 can prove absence; missing or malformed ps rows are unobservable.
    The caller owns this point-in-time batch, never a cross-refresh cache.
    Inside ``one_process_observation`` only the processes not observed yet
    are observed.
    """
    wanted = set(pids)
    observed = _OBSERVED.get()
    if observed is None:
        return _observe_identities(wanted)
    for pid in wanted & observed.processes.keys():
        observed.identities.setdefault(pid, _identity(observed.processes[pid]))
    if unobserved := wanted - observed.identities.keys():
        observed.identities.update(_observe_identities(unobserved))
    return {pid: observed.identities[pid] for pid in sorted(wanted)}


def _identity(observation: ProcessObservation) -> ProcessObservation:
    """An observation as a batch reports it, without the process's arguments."""
    if not isinstance(observation, ProcessPresent):
        return observation
    return ProcessPresent(replace(observation.identity, arguments=None))


def _observe_identities(pids: Iterable[int]) -> dict[int, ProcessObservation]:
    observations: dict[int, ProcessObservation] = {}
    pending: list[int] = []
    for pid in sorted(set(pids)):
        presence = _host_process_presence(pid)
        if presence is None:
            pending.append(pid)
        else:
            observations[pid] = presence
    if not pending:
        return observations
    output = _ps_column_output(
        pending[0], ("pid", "ppid", "lstart", "comm"), pids=pending
    )
    reason = (
        output.reason if isinstance(output, ProcessUnobservable) else "ps-unparseable"
    )
    observations.update((pid, ProcessUnobservable(pid, reason)) for pid in pending)
    if isinstance(output, ProcessUnobservable):
        return observations
    seen: set[int] = set()
    for line in output.splitlines():
        fields = line.split(maxsplit=1)
        if not fields or not fields[0].isdigit():
            continue
        pid = int(fields[0])
        if pid not in observations or pid not in pending:
            continue
        observations[pid] = (
            ProcessUnobservable(pid, "ps-unparseable")
            if pid in seen
            else _ps_identity(pid, line)
        )
        seen.add(pid)
    return observations


def _ps_column_output(
    pid: int, columns: tuple[str, ...], *, pids: Sequence[int] | None = None
) -> str | ProcessUnobservable:
    """Read the selected ``ps`` columns for one process, or why they cannot be."""
    selectors: list[str] = []
    for column in columns:
        selectors.extend(("-o", f"{column}="))
    # ``-ww`` keeps a free-form column whole: without it ``ps`` cuts the line
    # to an inherited ``COLUMNS``, as a Host Process started from a terminal
    # passes to its hooks, and a cut ``args`` loses the trailing flags an
    # adapter reads, such as a managed Codex daemon's ``--managed-daemon``.
    selection = str(pid) if pids is None else ",".join(str(value) for value in pids)
    args = ["ps", "-ww", "-p", selection, *selectors]
    with recording_command(args) as record:
        try:
            result = subprocess.run(
                args,
                text=True,
                capture_output=True,
                timeout=2,
                check=False,
                # Start times are compared as strings across processes, so the
                # locale and time zone they render in must not vary.
                env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
            )
        except OSError as exc:
            record.could_not_run(exc)
            return ProcessUnobservable(pid, "ps-unavailable")
        except subprocess.TimeoutExpired as exc:
            record.could_not_run(exc)
            return ProcessUnobservable(pid, "ps-timeout")
        record.exited(result.returncode)
    if result.returncode != 0:
        return ProcessUnobservable(pid, "ps-failed")
    return result.stdout


@dataclass(frozen=True, slots=True)
class OwnProcess:
    """One process of this command's user, by its program's name and start."""

    pid: int
    command: str
    started_at: datetime


@dataclass(frozen=True, slots=True)
class OwnProcesses:
    """Every process of this command's user that its PID namespace shows."""

    processes: tuple[OwnProcess, ...]


@dataclass(frozen=True, slots=True)
class OwnProcessesUnobservable:
    """The user's processes could not all be listed, for a ``ProcessUnobservable`` reason."""

    reason: str


OwnProcessList = Callable[[], OwnProcesses | OwnProcessesUnobservable]


def own_processes() -> OwnProcesses | OwnProcessesUnobservable:
    """List this user's processes with one ``ps``, never reading their arguments.

    A list that may lack a process is reported as unobservable: one made
    inside a sandbox or container, whose namespace hides the processes outside
    it, one with a row that cannot be read, and one without this command.
    """
    if process_namespace_is_isolated():
        return OwnProcessesUnobservable("isolated-namespace")
    args = ["ps", "-ww", "-A"]
    for column in ("uid", "pid", "lstart", "comm"):
        args.extend(("-o", f"{column}="))
    with recording_command(args) as record:
        try:
            result = subprocess.run(
                args,
                text=True,
                errors="replace",
                capture_output=True,
                timeout=2,
                check=False,
                # ``process_started_at`` reads the C locale's form, in UTC.
                env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
            )
        except OSError as exc:
            record.could_not_run(exc)
            return OwnProcessesUnobservable("ps-unavailable")
        except subprocess.TimeoutExpired as exc:
            record.could_not_run(exc)
            return OwnProcessesUnobservable("ps-timeout")
        record.exited(result.returncode)
    if result.returncode != 0:
        return OwnProcessesUnobservable("ps-failed")
    user = str(os.geteuid())
    found: list[OwnProcess] = []
    for line in result.stdout.splitlines():
        fields = line.split(maxsplit=7)
        if not fields or fields[0] != user:
            continue
        started_at = process_started_at(" ".join(fields[2:7]))
        if len(fields) < 8 or not fields[1].isdigit() or started_at is None:
            return OwnProcessesUnobservable("ps-unparseable")
        found.append(OwnProcess(int(fields[1]), fields[7], started_at))
    if os.getpid() not in {process.pid for process in found}:
        return OwnProcessesUnobservable("ps-unparseable")
    return OwnProcesses(tuple(found))


def process_terminal(pid: int) -> ProcessTerminal | ProcessUnobservable | None:
    """Observe the controlling terminal of one process of this PID namespace.

    Its start time comes from the same ``ps`` row, so a caller can tell that
    the terminal belongs to the process it recorded and not to a later one,
    and so does the terminal's foreground process group.
    """
    presence = _host_process_presence(pid)
    if isinstance(presence, ProcessAbsent):
        return None
    if presence is not None:
        return presence
    output = _ps_column_output(pid, ("lstart", "tty", "pgid", "tpgid"))
    if isinstance(output, ProcessUnobservable):
        return output
    fields = output.split()
    if len(fields) != 8:
        return ProcessUnobservable(pid, "ps-unparseable")
    # Linux prints ``?`` for no terminal and macOS ``??``.
    name = fields[5]
    path = None if not name.strip("?-") else f"/dev/{name}"
    if path is not None and not _names_own_terminal(pid, path):
        return ProcessUnobservable(pid, "isolated-terminal")
    foreground = path is not None and fields[6] == fields[7]
    return ProcessTerminal(" ".join(fields[:5]), path, foreground)


def _names_own_terminal(pid: int, path: str) -> bool:
    """Whether ``path`` is the same terminal for the process as for this command.

    ``ps`` makes the path from a device number, and on Linux each devpts
    mount numbers its terminals from 0. A process in a container that shares
    this PID namespace can therefore report ``/dev/pts/0`` for a terminal
    that is not this host's ``/dev/pts/0``.

    A standard descriptor open on a terminal of that number is the terminal
    itself, so it decides, also for a sandboxed process that has the host's
    terminal but no name for it. With all three redirected, what the name
    means from the process's own root does.
    """
    if sys.platform != "linux":
        return True
    try:
        named = os.stat(path)
        for descriptor in range(3):
            with suppress(OSError):
                held = os.stat(f"/proc/{pid}/fd/{descriptor}")
                if stat.S_ISCHR(held.st_mode) and held.st_rdev == named.st_rdev:
                    return os.path.samestat(held, named)
        return os.path.samestat(os.stat(f"/proc/{pid}/root{path}"), named)
    except OSError:
        return False


def process_started_at(started_at: str) -> datetime | None:
    """The instant a recorded ``ps`` start time names, or ``None`` if unreadable.

    The probe renders ``lstart`` in the C locale and UTC, so the recorded
    text is an exact instant on every supported platform.
    """
    try:
        return datetime.strptime(started_at, "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
    except ValueError:
        return None


# ``sysctl -n kern.boottime`` on macOS: ``{ sec = 1790159795, usec = 0 } ...``.
BOOT_SECONDS = re.compile(r"\bsec\s*=\s*(\d+)")


@cache
def host_boot_time() -> datetime | None:
    """When this host last booted, or ``None`` when the host cannot say.

    Read once per process: a reboot also ends the process asking.
    """
    return boot_time(Path("/proc/stat"))


def boot_time(stat: Path) -> datetime | None:
    """The boot time Linux's ``stat`` file records, else macOS's ``sysctl``."""
    try:
        for line in stat.read_text().splitlines():
            name, _, value = line.partition(" ")
            if name == "btime" and value.strip().isdigit():
                return datetime.fromtimestamp(int(value), tz=UTC)
    except OSError:
        pass
    args = ["sysctl", "-n", "kern.boottime"]
    with recording_command(args) as record:
        try:
            result = subprocess.run(
                args, text=True, capture_output=True, timeout=2, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            record.could_not_run(exc)
            return None
        record.exited(result.returncode)
    found = BOOT_SECONDS.search(result.stdout) if result.returncode == 0 else None
    if found is None:
        return None
    return datetime.fromtimestamp(int(found.group(1)), tz=UTC)


HARNESS_HOSTS: dict[Harness, Callable[[ProcessIdentity], bool]] = {
    adapter.harness: adapter.is_host_process for adapter in ADAPTERS.values()
}


@dataclass(frozen=True, slots=True)
class AgentAncestry:
    """What walking up from this command towards a harness process observed.

    ``located`` is the nearest enclosing supported harness process, if the
    walk reached one; ``unobservable_reason`` is why the walk stopped short
    when an ancestor could not be observed, such as ``isolated-namespace``.
    ``complete`` says the walk passed every ancestor up to the first process
    and none was a harness; without it, finding none proves nothing.
    ``shell_daemon`` is the harness whose shell daemon the walk passed before
    any harness process. The daemon identifies no session, so it is never
    ``located``.
    """

    located: tuple[Harness, ProcessIdentity] | None
    unobservable_reason: str | None = None
    complete: bool = False
    shell_daemon: Harness | None = None

    @property
    def nearest_harness(self) -> Harness | None:
        """The harness this command runs in, by its process or its shell daemon."""
        if self.shell_daemon is not None:
            return self.shell_daemon
        return None if self.located is None else self.located[0]


def observe_agent_ancestry(
    lookup: ProcessLookup = host_process_lookup,
    harness: Harness | None = None,
) -> AgentAncestry:
    """Walk this command's ancestry to the nearest supported harness process.

    With ``harness`` the walk matches only that harness's host processes;
    without it, any supported harness. Every ancestor is in this command's
    own PID namespace, so a harness that shares it, as in a devcontainer, is
    found wherever the command runs. An unobservable ancestor stops the walk
    with its reason, and so does a walk that ends without a harness inside
    a namespace that hides the processes outside it, so "sandboxed, cannot
    see" is never read as "no harness here".
    """
    hosts = HARNESS_HOSTS if harness is None else {harness: HARNESS_HOSTS[harness]}
    probe = recorded_process_lookup(lookup, pid_namespace())
    pid = os.getppid()
    seen: set[int] = set()
    daemon: Harness | None = None
    for _ in range(12):
        if pid <= 0 or pid in seen:
            break
        seen.add(pid)
        observed = probe(pid)
        if isinstance(observed, ProcessUnobservable):
            return AgentAncestry(None, observed.reason, shell_daemon=daemon)
        if not isinstance(observed, ProcessPresent):
            break
        info = observed.identity
        for name, matches in hosts.items():
            if matches(info):
                return AgentAncestry((name, info), shell_daemon=daemon)
            if daemon is None and ADAPTERS[name].is_shell_daemon(info):
                daemon = name
        pid = info.parent_pid
    if lookup is host_process_lookup and process_namespace_is_isolated():
        # The harness may run outside the namespace the walk could not leave.
        return AgentAncestry(None, "isolated-namespace", shell_daemon=daemon)
    return AgentAncestry(None, complete=pid <= 0, shell_daemon=daemon)


@cache
def pid_namespace() -> str | None:
    """This command's PID namespace, as Linux names it, or ``None`` where it cannot.

    A process cannot leave its PID namespace, so the answer is read once.
    A host without ``/proc``, such as macOS, names none.
    """
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return None


def hidden_process_lookup(pid: int) -> ProcessObservation:
    """Answer for a process outside this command's PID namespace: unobservable."""
    return ProcessUnobservable(pid, "isolated-namespace")


def recorded_process_lookup(
    lookup: ProcessLookup, namespace: str | None
) -> ProcessLookup:
    """The lookup that observes a process recorded in the PID namespace ``namespace``.

    A process recorded in another namespace than this command's is hidden
    from it, whether or not this command runs in a container, and one
    recorded in this namespace is observable even inside one: the host's
    lookup then probes it as this namespace's own. A process recorded
    without a namespace, or where this command cannot name its own, falls
    back on ``lookup`` itself, whose host form decides by whether this
    command runs where outside processes are hidden. An injected lookup
    stands for the probe alone, so only a different recorded namespace
    overrides it.
    """
    own = pid_namespace()
    known = namespace is not None and own is not None
    if known and namespace != own:
        return hidden_process_lookup
    if lookup is not host_process_lookup:
        return lookup
    if known or not process_namespace_is_isolated():
        return local_process_lookup
    return hidden_process_lookup


# Sandbox helpers that run a command as PID 2 of a fresh PID namespace: the
# Codex Linux sandbox and bubblewrap, which Claude Code's Linux sandbox uses.
# Neither is ever the host harness, and nothing on the host is visible from
# inside them, so probing a recorded PID there would only ever find PID reuse.
ISOLATING_INITS = ("codex-linux-sandbox", "bwrap")
# Docker and Podman leave a marker file at the container root; other engines
# name themselves in PID 1's control groups on cgroup v1 layouts. A markerless
# engine under cgroup v2 (PID 1's cgroup reads ``0::/``) is a known gap that
# still errs toward the old behaviour, never toward a false "gone".
CONTAINER_MARKERS = (".dockerenv", "run/.containerenv")
CONTAINER_CGROUP_TOKENS = ("docker", "libpod", "kubepods", "lxc", "containerd")


@cache
def process_namespace_is_isolated() -> bool:
    """Whether this command runs inside a sandbox's isolated PID namespace.

    A process cannot leave its PID namespace, so the answer is computed once
    per process rather than re-read from ``/proc`` on every liveness probe.
    """
    return namespace_is_isolated(Path("/"))


def namespace_is_isolated(root: Path) -> bool:
    """Whether the PID namespace at this filesystem root hides host processes.

    Sandbox helpers run as PID 1 of the namespace they unshare, and a
    container's PID 1 is its entrypoint; in both layouts a harness running
    outside is unobservable from inside, never gone.
    """
    for marker in CONTAINER_MARKERS:
        if (root / marker).exists():
            return True
    try:
        cmdline = (root / "proc/1/cmdline").read_bytes()
    except OSError:
        cmdline = b""
    executable = Path(cmdline.split(b"\0", 1)[0].decode(errors="replace")).name
    if executable in ISOLATING_INITS:
        return True
    try:
        cgroup = (root / "proc/1/cgroup").read_text()
    except OSError:
        return False
    return any(token in cgroup for token in CONTAINER_CGROUP_TOKENS)

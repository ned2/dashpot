"""Harness Adapters: how each supported harness identifies an Agent Session.

An adapter answers its harness's questions without Dashpot knowing the
harness's internals: which host process is the harness itself (never a
sandbox helper), what Agent Session Identity the harness lets a command
running inside the session see, whether that Host Process is exclusive to one
session, which of its hook events are designated location evidence
(ADR 0067), which accepted call gives a Sub-agent a turn whose start the
harness does not publish (ADR 0161), and what started a Sub-agent (ADR
0209). No harness documents its identity
variables as stable, so an adapter's claim is never trusted on its own:
Issue opt-in validates every claim against the lifecycle hook record the
harness published for the same Worktree, and a claim that names no such
record cannot create an Issue Binding.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AfterValidator, BeforeValidator

from ..core.errors import DashpotError
from ..core.harness_names import Harness, is_harness
from .claude_subagent_metadata import claude_code_subagent_parent
from .record_places import SESSION_ID
from .subagent_parents import SubagentParent

# ``processes`` imports this module's adapters to walk a command's ancestry,
# and each adapter's host-process predicate is typed on the ``ProcessIdentity``
# that walk hands it. The cycle is between a leaf module and its one consumer
# and exists only in annotations, so it is kept type-only rather than broken by
# moving the identity dataclass out of the module that observes it.
if TYPE_CHECKING:
    from .processes import ProcessIdentity

# Observes the process a Host Process is a child of; ``None`` when it is gone
# or could not be observed.
type ParentProbe = Callable[[], ProcessIdentity | None]


class HarnessError(DashpotError):
    """A harness name Dashpot does not support, or an identity claim it cannot parse."""


def _hook_session_identity(value: str) -> str:
    if not SESSION_ID.fullmatch(value):
        raise ValueError(
            "must be a hook session identity: contains unsupported characters"
        )
    return value


def _supported_harness(value: object) -> object:
    if not is_harness(value):
        raise ValueError(f"unsupported harness: {value!r}")
    return value


# The native session identity a harness publishes; the hook and Work Store
# records share one rule for it.
HookSessionIdentity = Annotated[str, AfterValidator(_hook_session_identity)]
# A persisted harness name: the ``Harness`` union types it, and the validator
# ahead of the union keeps the record's refusal naming the harness.
HarnessName = Annotated[Harness, BeforeValidator(_supported_harness)]
# Dashpot's own, documented way for a session to state its identity when the
# harness cannot be walked to and its native claim is absent or ambiguous:
# ``<harness>:<Agent Session Identity>``, validated like every other claim.
SESSION_OVERRIDE_VARIABLE = "DASHPOT_AGENT_SESSION"


@dataclass(frozen=True, slots=True)
class SessionIdentityClaim:
    """An Agent Session Identity a command's environment claims to run under.

    A claim is evidence to validate against the harness's hook record, never
    identity in itself. ``pid`` is the host PID the environment attributes to
    the harness, when it names one, and must agree with the record.
    ``delegate`` is the Sub-agent whose own shell made the claim, when the
    harness names the session that Sub-agent belongs to beside it: the claim
    then names that session, which the Sub-agent may read as but never act
    for (ADR 0067).
    """

    harness: Harness
    session_id: str
    source: str
    pid: int | None = None
    delegate: str | None = None


# A native hook event, as the harness wrote it to the publisher's stdin.
HookEvent = Mapping[str, object]

# The native field naming the delegated work an event belongs to: Codex and
# Claude Code both put ``agent_id`` on a sub-agent's hook events beside the
# parent's ``session_id``.
CHILD_SCOPE_FIELD = "agent_id"


def delegate_id(value: object) -> str | None:
    """The delegate a child-scoped event or record names, if it names one."""
    return value if isinstance(value, str) and value else None


def is_child_scoped(event: HookEvent) -> bool:
    """Whether a native hook event belongs to a Sub-agent rather than its session.

    A child-scoped event updates only its parent's live sub-agents; it never
    places, routes, binds, ends, or moves the parent (ADR 0067).
    """
    return delegate_id(event.get(CHILD_SCOPE_FIELD)) is not None


def _designates_nothing(_event: HookEvent) -> bool:
    return False


def _follows_up_nothing(_event: HookEvent) -> str | None:
    return None


def _knows_no_parent(_event: HookEvent, _agent: str) -> SubagentParent | None:
    return None


def _reports_no_commands(_event: HookEvent) -> int | None:
    return None


def _defers_nothing(_process: ProcessIdentity) -> bool:
    return False


def _supervises_nothing(_process: ProcessIdentity, _parent: ParentProbe) -> bool:
    return False


def _serves_nobody(_process: ProcessIdentity) -> bool:
    return False


def _keeps_no_daemon(_process: ProcessIdentity) -> bool:
    return False


@dataclass(frozen=True, slots=True)
class HarnessAdapter:
    """One supported harness's process and session identity contract."""

    harness: Harness
    is_host_process: Callable[[ProcessIdentity], bool]
    claim_session_identity: Callable[[Mapping[str, str]], SessionIdentityClaim | None]
    # Whether the host process serves exactly one Agent Session, so that
    # process being gone proves the session's own runtime ended. Only then can
    # a hook from a new process continue the session's Agent Run (ADR 0053).
    exclusive_session_process: bool = False
    # Whether a native hook event is this harness's designated location
    # evidence: where the harness itself says the session now executes, and
    # so the only evidence that may carry an Agent Run to another Worktree
    # (Live Relocation, ADR 0067). A tool call's working directory never is.
    locates: Callable[[HookEvent], bool] = _designates_nothing
    # Whether a ``SessionEnd`` from this Host Process may be the host's own
    # stop or restart rather than the session's end. Such an end is settled
    # by whether the host keeps running: a host that exits leaves the run an
    # Orphaned Agent Run (ADR 0086), and a session that starts again before
    # its end is settled keeps its run (ADR 0164).
    defers_session_end: Callable[[ProcessIdentity], bool] = _defers_nothing
    # Whether this Host Process runs its session for a supervisor that may
    # bring the session back in a new process after a ``SessionEnd``. Such an
    # end is settled by whether the session starts again (ADR 0187). The
    # second argument observes the Host Process's parent, and is called only
    # when the answer depends on it.
    is_supervised: Callable[[ProcessIdentity, ParentProbe], bool] = _supervises_nothing
    # The Sub-agent whose new turn a hook event says was started, as the
    # ``agent_id`` its hooks carry, when the event is an accepted call that
    # starts one: a turn whose own start the harness does not publish
    # (ADR 0161).
    follows_up: Callable[[HookEvent], str | None] = _follows_up_nothing
    # What started a Sub-agent of the session a hook event names, when the
    # harness says so anywhere Dashpot may read; None is unknown, and never
    # says the session itself started it (ADR 0209).
    subagent_parent: Callable[[HookEvent, str], SubagentParent | None] = (
        _knows_no_parent
    )
    # How many of the session's Background Commands a stop, its own or a
    # Sub-agent's, lists as running, or None where it lists no tasks. Only a
    # harness that wakes the session as one ends reports any (ADR 0113).
    background_commands: Callable[[HookEvent], int | None] = _reports_no_commands
    # Whether this Host Process is a server whose sessions people see through
    # clients elsewhere. Its own terminal, if it has one, is then not where
    # its sessions are shown (ADR 0198).
    serves_clients: Callable[[ProcessIdentity], bool] = _serves_nobody
    # Whether the harness's terminal clients each keep a Displayed-Session
    # Record. A session's pane is then found by those records alone, never by
    # its Host Process, whichever kind of server that is (ADR 0220).
    records_displayed_sessions: bool = False
    # Whether a permission ask says who asks. One that does not is the
    # session's as a whole: a listed Sub-agent may be what asks, so the
    # session's own turn neither begins with it nor ends it, and it is told
    # beside the hooks, so it says neither when a turn ended nor where the session
    # is (ADR 0223).
    names_asker: bool = True
    # Whether Dashpot observes this harness's permission asks at all: a
    # session whose harness reports none goes on reading ``running`` at one
    # (ADR 0219).
    observes_asks: bool = True
    # Whether a process is a daemon this harness keeps to run its shells under.
    # It is never a Host Process and identifies no session, but it may outlive
    # the Host Process that started it, and then it alone says that a shell
    # below it runs in the harness.
    is_shell_daemon: Callable[[ProcessIdentity], bool] = _keeps_no_daemon

    @property
    def tells_worker_asks(self) -> bool:
        """Whether a Worker of this harness that waits on an ask reads ``asking``.

        Where it does not, a Worker that reads ``running`` may be waiting for
        a person (ADR 0249).
        """
        return self.observes_asks and self.names_asker


def is_codex_host_process(process: ProcessIdentity) -> bool:
    """Whether a process is the Codex harness itself, never its sandbox helper."""
    name = Path(process.command).name.lower()
    arguments = (process.arguments or "").lower()
    if "codex-linux-sandbox" in arguments or "sandbox" in name:
        return False
    return name == "codex" or name.startswith("codex-")


def is_codex_managed_daemon(process: ProcessIdentity) -> bool:
    """Whether a Codex Host Process is the managed daemon, by its argument vector.

    Measured at 0.159.3 and 0.160.0, the daemon runs as ``codex app-server``
    with ``--managed-daemon``, beside ``--listen unix://`` and, when a
    terminal autostarted it, ``--remote-control``. A stop or restart of the
    daemon publishes ``SessionEnd`` for every thread it holds, as an idle
    unload does, and then exits (ADR 0086).
    """
    if not is_codex_host_process(process):
        return False
    tokens = (process.arguments or "").split()
    return "app-server" in tokens and "--managed-daemon" in tokens


# The words by which ``is_codex_managed_daemon`` still knows the daemon once a
# hook record is read back. The record keeps these in place of the daemon's own
# command line (ADR 0239).
CODEX_MANAGED_DAEMON_ARGUMENTS = "codex app-server --managed-daemon"


def is_codex_app_server(process: ProcessIdentity) -> bool:
    """Whether a Codex Host Process is an app-server, managed or not.

    Any ``app-server`` argument counts. One in a terminal's own prompt then
    only withholds that session's pane, while a missed server could show the
    wrong one.
    """
    return "app-server" in (process.arguments or "").split()


def is_claude_code_host_process(process: ProcessIdentity) -> bool:
    """Whether a process is the Claude Code harness itself.

    A process started through the launcher is named ``claude``. A worker of
    the background supervisor is named after its version instead, as are the
    supervisor and each worker's PTY host, so a version-shaped name admits
    only a process whose argument vector has a measured worker shape.
    """
    if Path(process.command).name.lower() == "claude":
        return True
    return is_claude_code_supervised_worker(process)


# The native installer's executable, and so the name of every process the
# background supervisor runs, is its version: ``2.1.285``.
CLAUDE_CODE_VERSION_NAME = re.compile(r"^\d+\.\d+\.\d+$")
CLAUDE_CODE_SPARE_WORKER_ARGUMENTS = "claude bg-spare --bg-spare "
# The executable's path is matched whole, so a home directory with a space in
# it still reads as one path.
CLAUDE_CODE_SPAWNED_WORKER_ARGUMENTS = re.compile(
    r"^/.*/claude/versions/(\d+\.\d+\.\d+) (?:--session-id|--resume) \S"
)


def is_claude_code_supervised_worker(process: ProcessIdentity) -> bool:
    """Whether a version-named process is a worker of Claude Code's supervisor.

    Measured on Linux at 2.1.276 and 2.1.285, a worker starts in one of three
    shapes: the installer's versioned executable with ``--session-id`` when
    spawned for a new session, the same with ``--resume <transcript>`` when
    the supervisor replaces a worker that died, or ``claude bg-spare`` when it
    claimed a pre-warmed spare, as a new session or a respawn may. Only the
    start of the argument vector counts, since a PTY host's arguments carry
    its worker's whole command after ``--``. The supervisor (``daemon run``),
    the PTY host (``bg-pty-host``), and the ``agents`` and ``attach`` clients
    have other shapes and are no session's worker, so they are never the host.
    """
    version = Path(process.command).name
    if not CLAUDE_CODE_VERSION_NAME.fullmatch(version):
        return False
    arguments = process.arguments or ""
    if arguments.startswith(CLAUDE_CODE_SPARE_WORKER_ARGUMENTS):
        return True
    spawned = CLAUDE_CODE_SPAWNED_WORKER_ARGUMENTS.match(arguments)
    return spawned is not None and str(spawned.group(1)) == version


CLAUDE_CODE_PTY_HOST_ARGUMENTS = "claude bg-pty-host --bg-pty-host "


def is_claude_code_pty_host(process: ProcessIdentity) -> bool:
    """Whether a process is the PTY host the background supervisor runs a worker in."""
    return CLAUDE_CODE_VERSION_NAME.fullmatch(
        Path(process.command).name
    ) is not None and (process.arguments or "").startswith(
        CLAUDE_CODE_PTY_HOST_ARGUMENTS
    )


def is_claude_code_background_session(
    process: ProcessIdentity, parent: ParentProbe
) -> bool:
    """Whether a Claude Code Host Process runs a ``--bg`` session for its supervisor.

    Only the supervisor starts a spare, so a claimed one's own argument
    vector says so, even once its PTY host has been killed. A replacement's
    does not: a person who runs the versioned executable with ``--resume``
    or ``--session-id`` starts a process of the same shape, and only the
    supervisor's is the child of a PTY host. Its hooks' environment settles
    nothing, since a client started from a worker's shell inherits
    ``CLAUDE_JOB_DIR``. Measured at 2.1.358 (ADR 0187).

    A parent that cannot be observed leaves it unknown, which is answered as
    supervised: settling a terminal's end only delays it, while ending a
    background session's at once loses its Issue Binding. A parent that is
    observed and is no PTY host settles it the other way, so a replacement
    whose PTY host was killed first is missed.
    """
    if not is_claude_code_supervised_worker(process):
        return False
    if (process.arguments or "").startswith(CLAUDE_CODE_SPARE_WORKER_ARGUMENTS):
        return True
    host = parent()
    return host is None or is_claude_code_pty_host(host)


def _codex_locates(event: HookEvent) -> bool:
    # Codex hooks report the turn's own ``cwd``, which follows a controller's
    # ``turn/start`` override and a ``-C`` resume. ``locates_session`` leaves
    # out a sub-agent's prompt, which is its own thread's, never its root's.
    return event.get("hook_event_name") == "UserPromptSubmit"


# The flattened hook names of the Codex tools that give a Sub-agent a new
# turn: multi-agent v2's ``followup_task`` and v1's ``send_input``. Codex
# 0.166.0 fires their ``PostToolUse`` only for a call it accepted, and the
# turn they start publishes no ``SubagentStart`` (ADR 0161).
CODEX_FOLLOW_UP_TOOLS = frozenset(
    {"collaborationfollowup_task", "multi_agent_v1send_input"}
)
# The thread-ID forms Codex parses a target as, with ``Uuid::parse_str``:
# simple, hyphenated, braced and URN, with hex digits in either case. Any
# other target is an agent path, which no hook pairs with the ``agent_id``
# Dashpot keys by.
_HEX = "[0-9A-Fa-f]"
_HYPHENATED = f"{_HEX}{{8}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{12}}"
CODEX_THREAD_ID_FORMS = re.compile(
    rf"{_HEX}{{32}}|{_HYPHENATED}|\{{{_HYPHENATED}\}}|urn:uuid:{_HYPHENATED}"
)


def _codex_follows_up(event: HookEvent) -> str | None:
    # Only the target is read: the follow-up's message and the tool's
    # response are the session's own words.
    if event.get("hook_event_name") != "PostToolUse":
        return None
    if event.get("tool_name") not in CODEX_FOLLOW_UP_TOOLS:
        return None
    tool_input = event.get("tool_input")
    target = tool_input.get("target") if isinstance(tool_input, Mapping) else None
    if not isinstance(target, str) or not CODEX_THREAD_ID_FORMS.fullmatch(target):
        return None
    # The hooks carry a thread's ``agent_id`` as Codex prints it.
    return str(uuid.UUID(target))


def _claude_code_locates(event: HookEvent) -> bool:
    # The worktree tools move the session itself and fire no lifecycle hook,
    # and their ``PostToolUse`` reports the Worktree it arrived at (ADR 0009).
    # ``ExitWorktree`` with ``remove`` deletes the Worktree it leaves, so only
    # ``keep`` is a move. Any other hook's ``cwd`` follows a persistent shell
    # ``cd``, which places the session but never carries its run (ADR 0074).
    if event.get("hook_event_name") != "PostToolUse":
        return False
    tool = event.get("tool_name")
    if tool == "EnterWorktree":
        return True
    tool_input = event.get("tool_input")
    if tool != "ExitWorktree" or not isinstance(tool_input, Mapping):
        return False
    action: object = tool_input.get("action")
    return action == "keep"


def _claude_code_background_commands(event: HookEvent) -> int | None:
    # ``background_tasks`` is every task of the session: its sub-agents, whose
    # own hooks list them, and its monitors are no commands. Only an entry's
    # type and status are read, since its command line may hold a secret, and
    # an entry of another shape counts for nothing (ADR 0227).
    tasks = event.get("background_tasks")
    if not isinstance(tasks, list):
        return None
    return sum(
        isinstance(task, Mapping)
        and task.get("type") == "shell"
        and task.get("status") == "running"
        for task in tasks
    )


# Codex's shell tool exports the thread a command runs in and, since
# 0.155.1, the root thread of its Agent Session, which is the ``session_id``
# every hook of the session publishes, its Sub-agents' included.
CODEX_THREAD_VARIABLE = "CODEX_THREAD_ID"
CODEX_SESSION_VARIABLE = "CODEX_SESSION_ID"


def _codex_claim(environ: Mapping[str, str]) -> SessionIdentityClaim | None:
    # A root's or a fork's shell carries one thread in both variables. A
    # Sub-agent's carries its own thread beside its root's, and no hook
    # publishes the Sub-agent's thread as a session (measured at 0.160.0),
    # so the claim names the root and the differing thread is the Sub-agent
    # the command runs in. Neither variable is documented, so the claim is
    # only ever accepted when a Codex hook record confirms the root.
    thread = _identity(environ.get(CODEX_THREAD_VARIABLE))
    if thread is None:
        return None
    root = _identity(environ.get(CODEX_SESSION_VARIABLE))
    if root is None or root == thread:
        return SessionIdentityClaim("codex", thread, "Codex environment")
    return SessionIdentityClaim(
        "codex",
        root,
        f"Codex environment of sub-agent {thread}",
        delegate=thread,
    )


def _claude_code_claim(environ: Mapping[str, str]) -> SessionIdentityClaim | None:
    # Claude Code's Bash tool exports its session identifier, which is the
    # ``session_id`` its hooks publish, beside the harness's own host PID.
    # Claude Code documents both in its environment variable reference, but
    # every process the shell starts inherits them, so the PID must agree
    # with the hook record, and the claim is only ever accepted when a Claude
    # Code hook record confirms it. A Sub-agent's shell exports the same two,
    # so its claim is its session's; the ``work`` commands it must not run are
    # refused by a hook, which is told whose call it is (ADR 0253).
    session_id = _identity(environ.get("CLAUDE_CODE_SESSION_ID"))
    if session_id is None:
        return None
    pid: int | None = None
    raw_pid = environ.get("CLAUDE_PID", "")
    if raw_pid.isdigit():
        pid = int(raw_pid)
    return SessionIdentityClaim(
        "claude-code", session_id, "Claude Code environment", pid
    )


# The names OpenCode's own server executable is installed under: by the curl
# install; by the npm package, on Linux too; and by OpenCode Desktop, which
# starts the shared service from the copy it bundles.
OPENCODE_SERVER_NAMES = frozenset({"opencode", "opencode.exe", "opencode-cli"})


def is_opencode_host_process(process: ProcessIdentity) -> bool:
    """Whether a process is an OpenCode server, by its executable's name.

    The shared service (``opencode serve --service``) and a ``--standalone``
    client's private server each run every plugin helper of their sessions as
    a direct child. Measured at 2.0.22, a shell command is one too. At 2.6.7
    it runs under an ``opencode-pty`` daemon, which is no Host Process: the
    walk passes it and reaches the server that started it. Once another
    release's server has replaced that one, the daemon is an orphan and no
    server is the shell's ancestor, so only the plugin's claim names it.
    :func:`is_opencode_shell_daemon` identifies no session: it has another
    harness's claim refused there, explains a refusal, and raises a doubt that
    a person runs the command. A client can be a shell's ancestor too:
    ``opencode run`` stands above the private ``opencode serve --stdio`` server
    it starts, measured at 2.6.7. By the 2.7.0 source, OpenCode Desktop's
    window, which its Linux package installs as ``opencode``, likewise stands
    above the ``opencode-cli serve --service`` it starts. The server is still
    the nearest match.
    """
    return Path(process.command).name.lower() in OPENCODE_SERVER_NAMES


# The daemon's own subcommand, at the start of the argument vector. The
# executable's path is matched up to its name, so a home directory with a
# space in it still reads as one path.
OPENCODE_SHELL_DAEMON_ARGUMENTS = re.compile(r"^(?:/.*/)?opencode-pty daemon(?: |$)")


def is_opencode_shell_daemon(process: ProcessIdentity) -> bool:
    """Whether a process is the ``opencode-pty`` daemon OpenCode runs shells under.

    Measured on Linux at 2.6.7, it runs as ``<cache>/opencode-pty daemon
    --runtime-dir <dir> --name <id>``. Both the executable's name and that
    subcommand must match, so a process with a similar name, or one that only
    names the daemon in its arguments, is not taken for it.
    """
    return (
        Path(process.command).name == "opencode-pty"
        and OPENCODE_SHELL_DAEMON_ARGUMENTS.match(process.arguments or "") is not None
    )


# How an OpenCode Host Process serves its sessions: the shared per-user
# service, a ``--standalone`` client's private server, or neither that Dashpot
# can tell. A session moving itself and a Lead's Workers are measured on the
# shared service only (ADR 0108).
OpenCodeHostMode = Literal["shared-service", "standalone", "unknown"]


def opencode_host_mode(process: ProcessIdentity) -> OpenCodeHostMode:
    """How an OpenCode Host Process serves its sessions, by its argument vector.

    Measured at 2.0.22, the shared service runs as ``<install>/opencode serve
    --service`` and a ``--standalone`` client's private server as
    ``<install>/opencode serve --stdio --port 0``. Any other process, an
    ``opencode serve`` a person started for ``--server <url>`` included, or
    one whose arguments could not be read, is unknown.
    """
    if not is_opencode_host_process(process):
        return "unknown"
    tokens = (process.arguments or "").split()
    if "serve" not in tokens:
        return "unknown"
    flags = tokens[tokens.index("serve") + 1 :]
    if "--service" in flags:
        return "shared-service"
    if "--stdio" in flags:
        return "standalone"
    return "unknown"


# OpenCode sets these on a shell the model runs, after every plugin hook;
# Dashpot's plugin deletes both on every shell first, so only OpenCode's own
# step for a model's shell can have set them again (ADR 0090).
OPENCODE_SESSION_VARIABLE = "OPENCODE_SESSION_ID"
OPENCODE_MARKER_VARIABLE = "OPENCODE"
# The Host Process pid Dashpot's plugin gives every shell it prepares.
OPENCODE_PID_VARIABLE = "DASHPOT_OPENCODE_PID"
# The plugin's v1 entry sets this on each shell OpenCode v1's ``shell.env``
# hook prepares, to the reason it cannot opt in: Dashpot observes OpenCode v2
# only (ADR 0090).
OPENCODE_REFUSAL_VARIABLE = "DASHPOT_OPENCODE_REFUSAL"
OPENCODE_V1_REFUSAL = "opencode-v1"


def _opencode_claim(environ: Mapping[str, str]) -> SessionIdentityClaim | None:
    # A claim is OpenCode's own session variable, valid only beside its
    # marker and the plugin's pid: an inherited ``OPENCODE_SESSION_ID`` alone
    # can name any session, so it is never a claim.
    session_id = _identity(environ.get(OPENCODE_SESSION_VARIABLE))
    raw_pid = environ.get(OPENCODE_PID_VARIABLE, "")
    if (
        session_id is None
        or environ.get(OPENCODE_MARKER_VARIABLE) != "1"
        or not raw_pid.isdigit()
    ):
        return None
    return SessionIdentityClaim(
        "opencode", session_id, "OpenCode environment", int(raw_pid)
    )


def opencode_shell_refusal(environ: Mapping[str, str], in_opencode: bool) -> str | None:
    """Why a command OpenCode ran without a claim cannot opt in; ``None`` for any other.

    A shell OpenCode v1 prepared carries the plugin's v1 refusal. A user
    shell, run through OpenCode's shell route (the TUI's ``!``),
    keeps the plugin's pid but loses the variables OpenCode sets only for a
    model's shell. A terminal runs no plugin hook, so it carries no pid;
    ``in_opencode`` says whether OpenCode is the nearest harness above it, by
    its server or by a shell daemon that outlived one. A model's shell on a
    server that has not loaded the plugin carries OpenCode's own variables
    without the pid, as a terminal that inherited them does, so that shell is
    told both.
    """
    if _opencode_claim(environ) is not None:
        return None
    if environ.get(OPENCODE_REFUSAL_VARIABLE) == OPENCODE_V1_REFUSAL:
        return (
            "this command runs in OpenCode v1, and Dashpot observes OpenCode v2 "
            "only; install OpenCode 2.x and run 'dashpot integrate opencode'"
        )
    if environ.get(OPENCODE_PID_VARIABLE, "").isdigit():
        return (
            "this command runs in a shell the user started in OpenCode, not "
            "one its agent ran; only an agent's command can opt in"
        )
    if in_opencode and (
        _identity(environ.get(OPENCODE_SESSION_VARIABLE)) is not None
        and environ.get(OPENCODE_MARKER_VARIABLE) == "1"
    ):
        return (
            "this command carries OpenCode's session variables but not the mark "
            "Dashpot's plugin gives an agent's command: either the OpenCode "
            "server running it has not loaded the plugin (check 'dashpot "
            "integrate opencode --status', then run 'opencode reload'), or it "
            "runs in an OpenCode terminal, which is no agent's command"
        )
    if in_opencode:
        return (
            "this command runs in an OpenCode terminal, which is no agent's "
            "command; only an agent's command can opt in"
        )
    return None


def _opencode_locates(event: HookEvent) -> bool:
    # OpenCode's ``session.moved`` keeps the session's identity and server
    # and changes where its later shells run; the helper writes a root's
    # move as this event alone (ADR 0090).
    return event.get("hook_event_name") == "SessionMoved"


# A daemon-hosted Codex terminal records the daemon, which serves many threads
# and outlives any one of them. The managed daemon's own stop or restart
# publishes the same ``SessionEnd`` as an unload, so its end is deferred.
CODEX = HarnessAdapter(
    harness="codex",
    is_host_process=is_codex_host_process,
    claim_session_identity=_codex_claim,
    locates=_codex_locates,
    defers_session_end=is_codex_managed_daemon,
    follows_up=_codex_follows_up,
    serves_clients=is_codex_app_server,
    observes_asks=False,
)

# One Claude Code process per session: its sub-agents share the parent's
# session as well as its process, and each supervised worker, a spare
# included, hosts one session for its whole life. Its worktree tools'
# ``PostToolUse`` are its designated location evidence, so a session that
# enters or returns from a Worktree takes its run with it (ADR 0067).
CLAUDE_CODE = HarnessAdapter(
    harness="claude-code",
    is_host_process=is_claude_code_host_process,
    claim_session_identity=_claude_code_claim,
    exclusive_session_process=True,
    locates=_claude_code_locates,
    is_supervised=is_claude_code_background_session,
    subagent_parent=claude_code_subagent_parent,
    background_commands=_claude_code_background_commands,
    names_asker=False,
)

# One OpenCode server serves every session of every location it has an
# instance for, and outlives each of them, so its exit never proves one
# session ended and a run never continues on its own (ADR 0090). A root
# session's move is its designated location evidence (ADR 0067).
OPENCODE = HarnessAdapter(
    harness="opencode",
    is_host_process=is_opencode_host_process,
    claim_session_identity=_opencode_claim,
    locates=_opencode_locates,
    records_displayed_sessions=True,
    is_shell_daemon=is_opencode_shell_daemon,
)

ADAPTERS: dict[Harness, HarnessAdapter] = {
    adapter.harness: adapter for adapter in (CODEX, CLAUDE_CODE, OPENCODE)
}


def locates_session(harness: Harness, event: HookEvent) -> bool:
    """Whether a hook event is its harness's designated, session-scoped location evidence.

    Only such an event may carry an Agent Run (ADR 0067): it is never a
    child-scoped event, and never ``SessionStart`` or ``SessionEnd``, which
    begin and end an incarnation rather than move one.
    """
    if is_child_scoped(event) or event.get("hook_event_name") in {
        "SessionStart",
        "SessionEnd",
    }:
        return False
    return adapter(harness).locates(event)


def followed_up_subagent(harness: Harness, event: HookEvent) -> str | None:
    """The Sub-agent an accepted follow-up call gave a new turn, if the event is one.

    Whichever thread made the call, its target joins the session's live
    Sub-agents; a target naming the session's own thread is no Sub-agent
    (ADR 0161).
    """
    target = adapter(harness).follows_up(event)
    return None if target is None or target == event.get("session_id") else target


def reported_commands(harness: Harness, event: HookEvent) -> int | None:
    """How many of its session's Background Commands a stop lists as running.

    None for any other event, and for a stop that lists no tasks. A Sub-agent's
    stop lists the whole session's, as the session's own does (ADR 0188).
    """
    if event.get("hook_event_name") not in ("Stop", "SubagentStop"):
        return None
    return adapter(harness).background_commands(event)


def adapter(harness: Harness) -> HarnessAdapter:
    """The adapter for a supported harness."""
    found = ADAPTERS.get(harness)
    if found is None:
        raise HarnessError(f"unsupported harness: {harness}")
    return found


# Every variable by which Dashpot recognizes a shell a harness prepared. A
# claim needs more than one of them, while any one is enough to doubt that a
# person runs a command (ADR 0213).
HARNESS_SHELL_VARIABLES = (
    SESSION_OVERRIDE_VARIABLE,
    CODEX_THREAD_VARIABLE,
    CODEX_SESSION_VARIABLE,
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_PID",
    OPENCODE_SESSION_VARIABLE,
    OPENCODE_MARKER_VARIABLE,
    OPENCODE_PID_VARIABLE,
    OPENCODE_REFUSAL_VARIABLE,
)


def override_claim(environ: Mapping[str, str]) -> SessionIdentityClaim | None:
    """The explicit ``DASHPOT_AGENT_SESSION`` claim, if the environment sets one."""
    raw = environ.get(SESSION_OVERRIDE_VARIABLE)
    if not raw:
        return None
    harness, separator, session_id = raw.partition(":")
    if not separator or not is_harness(harness) or _identity(session_id) is None:
        supported = ", ".join(ADAPTERS)
        raise HarnessError(
            f"{SESSION_OVERRIDE_VARIABLE} must be '<harness>:<session id>' with "
            f"a supported harness ({supported}); got {raw!r}"
        )
    return SessionIdentityClaim(harness, session_id, SESSION_OVERRIDE_VARIABLE)


def native_claims(environ: Mapping[str, str]) -> list[SessionIdentityClaim]:
    """Every harness's own Agent Session Identity claim, in adapter order."""
    claims: list[SessionIdentityClaim] = []
    for candidate in ADAPTERS.values():
        claim = candidate.claim_session_identity(environ)
        if claim is not None:
            claims.append(claim)
    return claims


def _identity(value: str | None) -> str | None:
    if not value or not SESSION_ID.fullmatch(value):
        return None
    return value

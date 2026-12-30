from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from dashpot.core.harness_names import Harness, harness_alternatives
from dashpot.sessions.harnesses import (
    ADAPTERS,
    CLAUDE_CODE,
    CODEX,
    OPENCODE,
    SESSION_OVERRIDE_VARIABLE,
    HarnessError,
    SessionIdentityClaim,
    adapter,
    is_child_scoped,
    locates_session,
    native_claims,
    opencode_host_mode,
    opencode_shell_refusal,
    override_claim,
)
from dashpot.sessions.processes import ProcessIdentity

STARTED = "Tue Aug 25 01:00:00 2026"


def test_each_supported_harness_has_one_adapter() -> None:
    assert set(ADAPTERS) == {"codex", "claude-code", "opencode"}
    assert adapter("codex") is CODEX
    assert adapter("claude-code") is CLAUDE_CODE
    assert adapter("opencode") is OPENCODE
    assert harness_alternatives() == "Codex, Claude Code, or OpenCode"
    with pytest.raises(HarnessError, match="unsupported harness"):
        adapter(cast("Harness", "cursor"))


def test_codex_adapter_never_treats_the_sandbox_helper_as_the_host() -> None:
    helper = ProcessIdentity(
        10, 20, "codex", STARTED, "codex-linux-sandbox --sandbox-policy-cwd /repo"
    )
    host = ProcessIdentity(20, 1, "codex", STARTED, "/usr/bin/codex")
    bwrap = ProcessIdentity(30, 1, "bwrap", STARTED, "bwrap --unshare-pid sh")

    assert CODEX.is_host_process(helper) is False
    assert CODEX.is_host_process(host) is True
    assert CLAUDE_CODE.is_host_process(bwrap) is False
    assert CLAUDE_CODE.is_host_process(ProcessIdentity(40, 1, "claude", STARTED))


VERSIONS = "/home/person/.local/share/claude/versions"
SESSION = "8730ba65-e1a8-4318-a083-a66c5e615b86"
DAEMON = "/tmp/cc-daemon-1000/b4bd083d"


# Argument vectors as ``ps`` reported them for the supervisor's processes on
# Linux (docs/spikes/measurements/issue-326-claude-trace.jsonl, and
# issue-160-claude-trace.jsonl at 2.1.276).
@pytest.mark.parametrize(
    ("command", "arguments", "host"),
    [
        pytest.param(
            "2.1.285",
            f"{VERSIONS}/2.1.285 --session-id {SESSION} fix it --name a",
            True,
            id="worker-spawned-for-its-session",
        ),
        pytest.param(
            "2.1.285",
            f"{VERSIONS}/2.1.285 --resume /config/projects/-r/{SESSION}.jsonl --name a",
            True,
            id="worker-resumed-after-a-crash",
        ),
        pytest.param(
            "2.1.276",
            f"claude bg-spare --bg-spare {DAEMON}/spare/cc5d327e.claim.sock",
            True,
            id="worker-claimed-from-a-spare",
        ),
        pytest.param(
            "2.1.285",
            f"/Users/A Person/.local/share/claude/versions/2.1.285 --session-id {SESSION}",
            True,
            id="worker-under-a-home-with-a-space",
        ),
        pytest.param(
            f"{VERSIONS}/2.1.285",
            f"{VERSIONS}/2.1.285 --session-id {SESSION} fix it",
            True,
            id="comm-given-as-the-executable-path",
        ),
        pytest.param(
            "2.1.285",
            f"{VERSIONS}/2.1.285 daemon run --origin transient --spawned-by {{}}",
            False,
            id="supervisor",
        ),
        pytest.param(
            "2.1.285",
            f"claude bg-pty-host --bg-pty-host {DAEMON}/pty/8730ba65.sock 200 50 -- "
            f"{VERSIONS}/2.1.285 --session-id {SESSION}",
            False,
            id="pty-host-carrying-its-workers-command",
        ),
        pytest.param(
            "2.1.285", f"{VERSIONS}/2.1.285 agents", False, id="agents-client"
        ),
        pytest.param(
            "2.1.285", f"{VERSIONS}/2.1.285 attach 8730ba65", False, id="attach-client"
        ),
        pytest.param(
            "2.1.283",
            "/opt/pin/claude/versions/2.1.283 --model m --agents {}",
            False,
            id="versioned-executable-without-a-worker-shape",
        ),
        pytest.param(
            "2.1.285",
            f"{VERSIONS}/2.1.284 --session-id {SESSION}",
            False,
            id="executable-of-another-version",
        ),
        pytest.param(
            "1.4.2",
            f"/opt/sync/1.4.2 --session-id {SESSION}",
            False,
            id="unrelated-version-named-process",
        ),
        pytest.param("2.1.285", None, False, id="version-name-alone"),
        pytest.param(
            "node",
            f"claude bg-spare --bg-spare {DAEMON}/spare/cc5d327e.claim.sock",
            False,
            id="worker-shape-without-a-version-name",
        ),
    ],
)
def test_claude_code_adapter_locates_a_supervised_worker_by_its_arguments(
    command: str, arguments: str | None, host: bool
) -> None:
    process = ProcessIdentity(50, 40, command, STARTED, arguments)

    assert CLAUDE_CODE.is_host_process(process) is host
    assert CODEX.is_host_process(process) is False


def test_codex_adapter_claims_the_thread_identity_its_hooks_publish() -> None:
    assert CODEX.claim_session_identity({}) is None
    assert CODEX.claim_session_identity({"CODEX_THREAD_ID": "not valid!"}) is None
    claim = CODEX.claim_session_identity({"CODEX_THREAD_ID": "01a0-thread"})
    assert claim == SessionIdentityClaim("codex", "01a0-thread", "Codex environment")


def test_a_codex_root_shell_claims_its_own_thread() -> None:
    # A root's or a fork's shell carries one thread in both variables.
    environ = {"CODEX_SESSION_ID": "01a0-root", "CODEX_THREAD_ID": "01a0-root"}

    claim = CODEX.claim_session_identity(environ)

    assert claim == SessionIdentityClaim("codex", "01a0-root", "Codex environment")


def test_a_codex_sub_agent_shell_claims_its_root_session() -> None:
    environ = {"CODEX_SESSION_ID": "01a0-root", "CODEX_THREAD_ID": "01a0-child"}

    claim = CODEX.claim_session_identity(environ)

    assert claim == SessionIdentityClaim(
        "codex",
        "01a0-root",
        "Codex environment of sub-agent 01a0-child",
        delegate="01a0-child",
    )


@pytest.mark.parametrize(
    "environ",
    [
        pytest.param({"CODEX_SESSION_ID": "01a0-root"}, id="no-thread"),
        pytest.param(
            {"CODEX_SESSION_ID": "01a0-root", "CODEX_THREAD_ID": "not valid!"},
            id="unparseable-thread",
        ),
    ],
)
def test_a_codex_root_alone_is_no_claim(environ: dict[str, str]) -> None:
    # Codex always exports the thread beside the root, so a root alone is
    # not a shell Codex prepared, and an OpenCode shell blanks the thread.
    assert CODEX.claim_session_identity(environ) is None


@pytest.mark.parametrize("root", ["", "not valid!"])
def test_a_codex_thread_without_a_readable_root_claims_the_thread(root: str) -> None:
    # A release before 0.155.1 exports the thread alone, as an empty or
    # unreadable root leaves it.
    environ = {"CODEX_SESSION_ID": root, "CODEX_THREAD_ID": "01a0-thread"}

    claim = CODEX.claim_session_identity(environ)

    assert claim == SessionIdentityClaim("codex", "01a0-thread", "Codex environment")


MEASUREMENTS = Path(__file__).resolve().parents[1] / "docs/spikes/measurements"


@pytest.mark.parametrize(
    "trace", ["issue-420-codex-trace.jsonl", "issue-448-codex-trace.jsonl"]
)
def test_every_measured_codex_shell_claims_the_session_its_hooks_publish(
    trace: str,
) -> None:
    # Codex 0.160.0's retained traces: each shell a lead or worker ran, and
    # each hook the session published. A worker's hooks carry the root's
    # ``session_id``, and its ``SubagentStart`` pairs that with its thread.
    records: list[dict[str, Any]] = [
        json.loads(line)
        for line in (MEASUREMENTS / trace).read_text(encoding="utf-8").splitlines()
    ]
    hooks = [record["payload"] for record in records if record["kind"] == "hook"]
    sessions = {hook["session_id"] for hook in hooks}
    started = {
        (hook["session_id"], hook["agent_id"])
        for hook in hooks
        if hook["hook_event_name"] == "SubagentStart"
    }
    shells = [
        record["env"]
        for record in records
        if record["kind"] == "command" and record["phase"] == "start"
    ]
    claims = [CODEX.claim_session_identity(environ) for environ in shells]

    assert shells
    assert any(claim is not None and claim.delegate is None for claim in claims)
    assert any(claim is not None and claim.delegate is not None for claim in claims)
    for environ, claim in zip(shells, claims, strict=True):
        assert claim is not None
        assert claim.session_id in sessions
        thread = environ["CODEX_THREAD_ID"]
        if claim.delegate is None:
            assert claim.session_id == thread
        else:
            assert claim.delegate == thread
            assert (claim.session_id, thread) in started
            assert thread not in sessions


def test_claude_code_adapter_claims_session_identity_with_its_host_pid() -> None:
    assert CLAUDE_CODE.claim_session_identity({"CLAUDE_PID": "7"}) is None
    claim = CLAUDE_CODE.claim_session_identity(
        {"CLAUDE_CODE_SESSION_ID": "01c7-session", "CLAUDE_PID": "63792"}
    )
    assert claim == SessionIdentityClaim(
        "claude-code", "01c7-session", "Claude Code environment", 63792
    )
    without_pid = CLAUDE_CODE.claim_session_identity(
        {"CLAUDE_CODE_SESSION_ID": "01c7-session", "CLAUDE_PID": "n/a"}
    )
    assert without_pid is not None
    assert without_pid.pid is None


@pytest.mark.parametrize(
    ("command", "hosts"),
    [
        ("opencode", True),
        ("opencode.exe", True),
        # OpenCode Desktop's bundled server; macOS reports the whole path.
        ("opencode-cli", True),
        ("/Applications/OpenCode.app/Contents/Resources/opencode-cli", True),
        # Other executables of OpenCode's, and names that only resemble one.
        ("opencode-desktop", False),
        ("opencode-pty", False),
        ("opencode-client", False),
        ("my-opencode-cli", False),
        ("node", False),
    ],
)
def test_opencode_adapter_accepts_each_name_its_server_is_installed_under(
    command: str, hosts: bool
) -> None:
    process = ProcessIdentity(4100, 1, command, STARTED, "opencode-cli serve")

    assert OPENCODE.is_host_process(process) is hosts
    assert not CODEX.is_host_process(process)
    assert not CLAUDE_CODE.is_host_process(process)


def test_opencode_adapter_hosts_only_the_opencode_backend() -> None:
    backend = ProcessIdentity(
        4100, 1, "opencode", STARTED, "/home/person/.opencode/bin/opencode serve"
    )
    command = ProcessIdentity(4200, 4100, "MainThread", STARTED, "node build.mjs")

    assert OPENCODE.is_host_process(backend) is True
    assert OPENCODE.is_host_process(command) is False
    assert OPENCODE.exclusive_session_process is False


@pytest.mark.parametrize(
    ("command", "arguments", "mode"),
    [
        # The command lines the #163 acceptance run recorded at 2.0.22.
        (
            "opencode",
            "/home/person/.opencode/bin/opencode serve --service",
            "shared-service",
        ),
        (
            "opencode",
            "/home/person/.opencode/bin/opencode serve --stdio --port 0",
            "standalone",
        ),
        # The npm install's server, and a home directory with a space in it.
        (
            "opencode.exe",
            "/usr/lib/node_modules/opencode.exe serve --service",
            "shared-service",
        ),
        (
            "opencode",
            "/home/a person/.opencode/bin/opencode serve --stdio --port 0",
            "standalone",
        ),
        # The server OpenCode Desktop starts, from the copy it stages.
        (
            "opencode-cli",
            "/home/a person/.local/share/rune-opencode.stable/cli/2.7.0-x64-0a1b2c3d4e5f/"
            "opencode-cli serve --service",
            "shared-service",
        ),
        # A server a person started for ``--server <url>`` is neither.
        (
            "opencode",
            "/home/person/.opencode/bin/opencode serve --port 4096",
            "unknown",
        ),
        # A client is never a Host Process, whatever its flags.
        ("opencode", "opencode run --standalone --title S", "unknown"),
        ("node", "node opencode serve --service", "unknown"),
        ("opencode", None, "unknown"),
        ("opencode", "", "unknown"),
    ],
)
def test_opencode_host_mode_reads_the_servers_argument_vector(
    command: str, arguments: str | None, mode: str
) -> None:
    process = ProcessIdentity(4100, 1, command, STARTED, arguments)

    assert opencode_host_mode(process) == mode


def test_opencode_adapter_claims_only_a_models_shell_the_plugin_prepared() -> None:
    complete = {
        "OPENCODE_SESSION_ID": "ses_01root",
        "OPENCODE": "1",
        "DASHPOT_OPENCODE_PID": "4100",
    }

    assert OPENCODE.claim_session_identity(complete) == SessionIdentityClaim(
        "opencode", "ses_01root", "OpenCode environment", 4100
    )
    for variable, value in (
        ("OPENCODE_SESSION_ID", ""),
        ("OPENCODE", ""),
        ("DASHPOT_OPENCODE_PID", "n/a"),
    ):
        assert OPENCODE.claim_session_identity({**complete, variable: value}) is None


PTY = "/home/a person/.cache/opencode/bin/opencode-pty/0.6.1-601fc891dd061e87"


@pytest.mark.parametrize(
    ("command", "arguments", "daemon"),
    [
        (
            "opencode-pty",
            f"{PTY}/opencode-pty daemon --runtime-dir /run --name 1",
            True,
        ),
        # macOS reports the executable's whole path as its command.
        (f"{PTY}/opencode-pty", f"{PTY}/opencode-pty daemon --name 1", True),
        ("opencode-pty", "opencode-pty daemon", True),
        ("opencode-pty", None, False),
        ("opencode-pty", f"{PTY}/opencode-pty attach daemon", False),
        ("opencode-pty", f"{PTY}/opencode-pty daemonize", False),
        ("my-opencode-pty", f"{PTY}/opencode-pty daemon", False),
        ("bash", f"bash {PTY}/opencode-pty daemon", False),
    ],
)
def test_only_opencodes_own_daemon_is_its_shell_daemon(
    command: str, arguments: str | None, daemon: bool
) -> None:
    process = ProcessIdentity(10, 1, command, STARTED, arguments)

    assert OPENCODE.is_shell_daemon(process) is daemon
    # It never becomes a Host Process, and no other harness claims it.
    assert not any(found.is_host_process(process) for found in ADAPTERS.values())
    assert not CODEX.is_shell_daemon(process)
    assert not CLAUDE_CODE.is_shell_daemon(process)


def test_opencode_shell_refusal_says_which_shell_it_is() -> None:
    assert opencode_shell_refusal({}, in_opencode=False) is None
    user = opencode_shell_refusal({"DASHPOT_OPENCODE_PID": "4100"}, in_opencode=True)
    assert user is not None
    assert "a shell the user started in OpenCode" in user
    terminal = opencode_shell_refusal({}, in_opencode=True)
    assert terminal is not None
    assert "OpenCode terminal" in terminal
    inherited = {"OPENCODE_SESSION_ID": "ses_inherited", "OPENCODE": "1"}
    unplugged = opencode_shell_refusal(inherited, in_opencode=True)
    assert unplugged is not None
    assert "has not loaded the plugin" in unplugged
    assert "OpenCode terminal" in unplugged
    # Either variable alone is no sign of a model's shell.
    for name in inherited:
        alone = opencode_shell_refusal({name: inherited[name]}, in_opencode=True)
        assert alone == terminal
    assert opencode_shell_refusal(inherited, in_opencode=False) is None
    refused = {"DASHPOT_OPENCODE_REFUSAL": "opencode-v1"}
    for in_opencode in (True, False):
        v1 = opencode_shell_refusal(refused, in_opencode=in_opencode)
        assert v1 is not None
        assert "runs in OpenCode v1, and Dashpot observes OpenCode v2 only" in v1
        assert "install OpenCode 2.x and run" in v1
    other = {"DASHPOT_OPENCODE_REFUSAL": "another"}
    assert opencode_shell_refusal(other, in_opencode=False) is None
    # A v1 shell carries the refusal before any pid it might also have.
    both = {**refused, "DASHPOT_OPENCODE_PID": "4100"}
    v1_first = opencode_shell_refusal(both, in_opencode=True)
    assert v1_first is not None
    assert "runs in OpenCode v1" in v1_first


def test_native_claims_report_every_harness_present_in_adapter_order() -> None:
    environ = {"CLAUDE_CODE_SESSION_ID": "cc", "CODEX_THREAD_ID": "cx"}

    claims = native_claims(environ)

    assert [claim.harness for claim in claims] == ["codex", "claude-code"]
    assert native_claims({}) == []


def test_override_claim_is_explicit_and_validated_in_shape() -> None:
    assert override_claim({}) is None
    claim = override_claim({SESSION_OVERRIDE_VARIABLE: "claude-code:01c7-session"})
    assert claim == SessionIdentityClaim(
        "claude-code", "01c7-session", SESSION_OVERRIDE_VARIABLE
    )
    for raw in ("01c7-session", "cursor:abc", "codex:", "codex:bad value"):
        with pytest.raises(HarnessError, match=SESSION_OVERRIDE_VARIABLE):
            override_claim({SESSION_OVERRIDE_VARIABLE: raw})


@pytest.mark.parametrize(
    ("harness", "event", "locates"),
    [
        ("codex", {"hook_event_name": "UserPromptSubmit"}, True),
        ("codex", {"hook_event_name": "UserPromptSubmit", "agent_id": "child"}, False),
        ("codex", {"hook_event_name": "Stop"}, False),
        ("codex", {"hook_event_name": "SessionStart"}, False),
        ("codex", {"hook_event_name": "SessionEnd"}, False),
        (
            "claude-code",
            {"hook_event_name": "PostToolUse", "tool_name": "EnterWorktree"},
            True,
        ),
        (
            "claude-code",
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "ExitWorktree",
                "tool_input": {"action": "keep"},
            },
            True,
        ),
        # ``remove`` deletes the Worktree it leaves; it is not a move.
        (
            "claude-code",
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "ExitWorktree",
                "tool_input": {"action": "remove"},
            },
            False,
        ),
        (
            "claude-code",
            {"hook_event_name": "PostToolUse", "tool_name": "ExitWorktree"},
            False,
        ),
        (
            "claude-code",
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "ExitWorktree",
                "tool_input": "keep",
            },
            False,
        ),
        (
            "claude-code",
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "EnterWorktree",
                "agent_id": "child",
            },
            False,
        ),
        # A persistent shell ``cd`` moves every later hook's ``cwd``.
        ("claude-code", {"hook_event_name": "PostToolUse", "tool_name": "Bash"}, False),
        (
            "claude-code",
            {"hook_event_name": "PreToolUse", "tool_name": "EnterWorktree"},
            False,
        ),
        ("claude-code", {"hook_event_name": "UserPromptSubmit"}, False),
        ("claude-code", {"hook_event_name": "Stop"}, False),
        ("claude-code", {"hook_event_name": "SessionStart"}, False),
        (
            "codex",
            {"hook_event_name": "PostToolUse", "tool_name": "EnterWorktree"},
            False,
        ),
    ],
)
def test_only_designated_session_scoped_evidence_locates_a_session(
    harness: Harness, event: dict[str, object], locates: bool
) -> None:
    assert locates_session(harness, event) is locates


def test_an_event_naming_a_delegate_is_child_scoped() -> None:
    assert is_child_scoped({"agent_id": "a686b12"}) is True
    assert is_child_scoped({"agent_id": ""}) is False
    assert is_child_scoped({"agent_id": 7}) is False
    assert is_child_scoped({}) is False

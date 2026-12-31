from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from dashpot import entry
from dashpot.cli.root import app
from dashpot.sessions.work_refusal import (
    CHANGING_COMMANDS,
    changing_command,
    pending_tool_call,
    refusal,
)


def tool_call(
    command: object = "uv run dashpot work stop", **fields: Any
) -> dict[str, Any]:
    """A Sub-agent's Bash call as Claude Code 2.1.358 describes it to the hook."""
    return {
        "session_id": "s1",
        "cwd": "/repo",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "Run it"},
        "agent_id": "a1",
        "agent_type": "general-purpose",
        **fields,
    }


def run_hook(text: bytes, monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    """The hook command's status, and what it passed to the publisher."""
    published: list[str] = []

    def publish(stream: io.TextIOWrapper) -> int:
        published.append(stream.read())
        return 1

    monkeypatch.setattr("dashpot.hook.claude_code_main", publish)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text)))
    return entry.claude_code_hook(), published


def test_every_work_command_but_show_changes_issue_work() -> None:
    work = app.resolved_commands()["work"]

    names = {name for name in work.resolved_commands() if not name.startswith("-")}

    assert names - {"show"} == CHANGING_COMMANDS


@pytest.mark.parametrize("name", sorted(CHANGING_COMMANDS))
def test_each_changing_command_is_found(name: str) -> None:
    assert changing_command(f"dashpot work {name} 944") == name


@pytest.mark.parametrize(
    "command",
    [
        "uv run dashpot work stop",
        "uv run --no-project dashpot work stop",
        "uv run --project ../other dashpot work stop",
        "uvx dashpot work stop",
        ".venv/bin/dashpot work stop",
        "'/home/example/my tools/dashpot' work 'stop'",
        "python3 -m dashpot work stop",
        "/usr/bin/python3.13 -m dashpot work stop",
        'cd "$(git rev-parse --show-toplevel)" && dashpot work stop',
        'cd "$(dirname "$HOME/x")" && dashpot work stop',
        "cd /repo && dashpot work stop",
        "git status; dashpot work stop",
        "true || dashpot work stop | tail -1",
        "yes | dashpot work stop",
        "dashpot work stop 2>&1 >log",
        "dashpot work stop&",
        "DASHPOT_STATE_DIR=/x dashpot work stop",
        "env A=1 dashpot work stop",
        "timeout 5s dashpot work stop",
        "(dashpot work stop)",
        "{ dashpot work stop; }",
        "echo $(dashpot work stop)",
        "echo `dashpot work stop`",
        "if true; then dashpot work stop; fi",
        "for one in 1 2; do dashpot work stop; done",
        "echo one\ndashpot work stop",
        "dashpot \\\n  work stop",
        "# first\ndashpot work stop",
        "dashpot work show && dashpot work stop",
        "dashpot work stop <<EOF\nnote\nEOF",
        "cat <<< text; dashpot work stop",
    ],
)
def test_a_command_that_ends_issue_work_is_found(command: str) -> None:
    assert changing_command(command) == "stop"


@pytest.mark.parametrize(
    "command",
    [
        "true",
        "dashpot work show",
        "uv run dashpot work show",
        "dashpot work",
        "dashpot",
        "dashpot work stop --help",
        "dashpot worktree create 944",
        "dashpot worktree remove stop",
        "echo dashpot work stop",
        "echo 'then; dashpot work stop'",
        'git commit -m "Refuse it; dashpot work stop (#944)"',
        # As Claude Code passes a message of several lines. Its quotes stand
        # inside the substitution, so they do not end the one around it.
        "git commit -m \"$(cat <<'EOF'\n"
        'Never run "cd x && dashpot work stop" yourself.\nEOF\n)"',
        "git commit -m \"$(cat <<'EOF'\n"
        'It said "never run `dashpot work stop` yourself".\nEOF\n)"',
        'git commit -m "$(cat <<\'EOF\'\na) one "; dashpot work stop; " two\nEOF\n)"',
        "grep -rn 'dashpot work stop' docs",
        "rg dashpot work stop",
        "true # dashpot work stop",
        "cat <<'EOF' > note\ndashpot work stop\nEOF",
        "other-dashpot work stop",
        "python scripts/check.py dashpot work stop",
        # Left to run, since what they run cannot be read from the text alone.
        "bash -c 'dashpot work stop'",
        "run=dashpot; $run work stop",
        'echo "$(dashpot work stop)"',
        'echo "`date`"; dashpot work stop',
        'echo "$(git log --grep "don\'t")" && dashpot work stop',
        """x="$(grep '"' f)"; uv run dashpot work show""",
        "dashpot work stop 'unfinished",
    ],
)
def test_any_other_command_is_left_to_run(command: str) -> None:
    assert changing_command(command) is None


def test_a_sub_agents_command_is_denied_with_the_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status, published = run_hook(json.dumps(tool_call()).encode(), monkeypatch)

    # Status 2 would block whatever the output says, so a refusal exits 0.
    assert (status, published) == (0, [])
    answer = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "deny"
    reason = answer["permissionDecisionReason"]
    assert "'dashpot work stop'" in reason
    assert "belong to the main session" in reason
    assert "'dashpot work show' is allowed" in reason


def main_session(**fields: Any) -> dict[str, Any]:
    event = tool_call(**fields)
    del event["agent_id"]
    return event


@pytest.mark.parametrize(
    "event",
    [
        pytest.param(main_session(), id="main session started with --agent"),
        pytest.param(tool_call("dashpot work show"), id="work show"),
        pytest.param(tool_call(agent_id=""), id="empty agent"),
        pytest.param(tool_call(agent_id=7), id="agent that is not text"),
        pytest.param(tool_call(tool_name="Write"), id="another tool"),
        pytest.param(tool_call(["dashpot"]), id="command that is not text"),
        pytest.param(tool_call(tool_input=None), id="no input"),
    ],
)
def test_a_call_that_is_not_refused_gets_no_answer_and_is_not_published(
    event: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_hook(json.dumps(event).encode(), monkeypatch) == (0, [])
    assert capsys.readouterr().out == ""
    assert refusal(event) is None


@pytest.mark.parametrize(
    "text",
    [
        b'{"hook_event_name": "Stop", "last_assistant_message": "PreToolUse"}',
        b'{"hook_event_name": "Stop"}',
        b'["PreToolUse"]',
        b'{"hook_event_name": "PreToolUse"',
        b'"PreToolUse\xff"',
        b'"PreToolUse"' + b"[" * 200_000,
        b"[" * 200_000 + b'"PreToolUse"',
    ],
)
def test_any_other_input_is_the_publishers(
    text: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pending_tool_call(text) is None
    if b"\xff" not in text:
        assert run_hook(text, monkeypatch) == (1, [text.decode()])
    assert capsys.readouterr().out == ""


def test_the_answer_loads_no_publisher(tmp_path: Path) -> None:
    program = (
        "import sys\nfrom dashpot.entry import claude_code_hook\n"
        "status = claude_code_hook()\n"
        "print(status, 'pydantic' in sys.modules, 'dashpot.hook' in sys.modules)"
    )

    completed = subprocess.run(
        [sys.executable, "-c", program],
        cwd=tmp_path,
        input=json.dumps(tool_call()).encode(),
        capture_output=True,
        check=True,
    )

    answer, loaded = completed.stdout.decode().splitlines()
    assert '"deny"' in answer
    assert loaded.split() == ["0", "False", "False"]
    assert not list(tmp_path.iterdir())

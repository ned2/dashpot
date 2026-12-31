"""Refuse a Claude Code Sub-agent's ``dashpot work`` commands that change Issue work.

A Sub-agent's shell carries its session's own identity, so the command cannot
tell whose it is, and a Worker's ``work stop`` would end its Lead's Agent Run.
Claude Code's ``PreToolUse`` hook does name the Sub-agent, so it is refused
there, before the command runs (ADR 0253).

It is a safety net and not a boundary: it reads the common ways to write such
a command, and lets run whatever it cannot read. It runs while Claude Code
waits, so it loads the standard library alone (ADR 0190).
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterator, Mapping
from pathlib import PurePath
from typing import Any

TOOL_CALL_EVENT = "PreToolUse"
# Every ``work`` command but ``show``, which changes nothing.
CHANGING_COMMANDS = frozenset(
    {"start", "stop", "relocate", "assign", "unassign", "forget-subagents"}
)
# What the shell or another program reads before the command it goes on to run.
_LEADING_WORDS = frozenset(
    {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time"}
    | {"command", "env", "exec", "nohup", "timeout", "uv", "uvx", "run", "tool"}
)
# An assignment, a duration and an interpreter stand there too.
_LEADING_WORD = re.compile(r"\w+=.*|[\d.]+[smhd]?|(?:.*/)?python[\d.]*", re.DOTALL)
# A substitution inside double quotes has quotes of its own. Text with one that
# holds a here-document, as a commit message's does, a parenthesis or a deeper
# substitution matches no token, so it is not read at all.
_TOKEN = re.compile(
    r"""
    (?P<skipped> [ \t\r]+ | \\\n | \#[^\n]* | <<< | &>>? | \d*(?:<(?!<)|>)[>&|]? )
    | (?P<heredoc> \d*<< )
    | (?P<end> [;&|()\n`] )
    | (?P<word> (?:
        [^\s;&|()<>`'"\\] | \\. | '[^']*'
        | " (?:
            [^"\\$`] | \\. | \$(?!\()
            | \$\( (?:
                [^()"'`\\<] | <(?!<) | \\. | '[^']*' | "(?:[^"\\$`]|\\.|\$(?!\())*"
              )* \)
          )* "
      )+ )
    """,
    re.VERBOSE | re.DOTALL,
)


def pending_tool_call(text: bytes) -> Mapping[str, Any] | None:
    """The ``PreToolUse`` event in the hook input ``text``.

    ``None`` for any other event and for input that cannot be read, which are
    the publisher's to record and to report.
    """
    if TOOL_CALL_EVENT.encode() not in text:
        return None
    try:
        event = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(event, dict) or event.get("hook_event_name") != TOOL_CALL_EVENT:
        return None
    return event


def refusal(event: Mapping[str, Any]) -> str | None:
    """The hook output that refuses a tool call, or ``None`` to let it run.

    Only ``agent_id`` makes the call a Sub-agent's: a session started with
    ``--agent`` has an ``agent_type`` too.
    """
    given = event.get("tool_input")
    command = given.get("command") if isinstance(given, dict) else None
    agent = event.get("agent_id")
    if not (isinstance(agent, str) and agent) or not isinstance(command, str):
        return None
    if event.get("tool_name") != "Bash":
        return None
    name = changing_command(command)
    if name is None:
        return None
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": TOOL_CALL_EVENT,
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Dashpot refused 'dashpot work {name}', so nothing in this "
                    "command ran. Commands that change Issue work belong to the "
                    "main session: a sub-agent shares its Agent Run, and would "
                    "change it for the whole session. 'dashpot work show' is "
                    "allowed. If the Issue work needs changing, say so in your "
                    "report instead."
                ),
            }
        }
    )


def changing_command(command: str) -> str | None:
    """The ``work`` command that shell text would run and that changes Issue work.

    ``None`` where it runs none, only mentions one, or cannot be read.
    """
    if "dashpot" not in command:
        return None
    for words in _simple_commands(command):
        name = _work_command(words)
        if name is not None:
            return name
    return None


def _simple_commands(command: str) -> list[list[str]]:
    """The words of each simple command in shell text; none where it cannot be read.

    Reading stops at a here-document, whose lines are not commands.
    """
    commands: list[list[str]] = [[]]
    position = 0
    while position < len(command):
        token = _TOKEN.match(command, position)
        if token is None:
            return []
        position = token.end()
        if token.lastgroup == "heredoc":
            break
        if token.lastgroup == "end":
            commands.append([])
        elif token.lastgroup == "word":
            try:
                commands[-1].append("".join(shlex.split(token[0])))
            except ValueError:
                # It pairs the quotes in a substitution as if they were outside.
                return []
    return commands


def _work_command(words: list[str]) -> str | None:
    """The changing ``work`` command a simple command runs, if it runs one."""
    rest: Iterator[str] = iter(words)
    previous = ""
    for word in rest:
        name = PurePath(word).name
        if name == "dashpot":
            break
        # An option may take the next word as its value.
        if not (
            name in _LEADING_WORDS
            or word.startswith("-")
            or previous.startswith("-")
            or _LEADING_WORD.fullmatch(word)
        ):
            return None
        previous = word
    group, name, *arguments = [*rest, "", ""]
    if group != "work" or name not in CHANGING_COMMANDS:
        return None
    return None if {"--help", "-h"}.intersection(arguments) else name

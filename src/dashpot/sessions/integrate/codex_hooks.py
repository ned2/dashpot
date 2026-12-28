"""Ask Codex which hooks it loads, and report whether it runs Dashpot's.

Codex runs a user hook only once the person has approved its exact
definition, and skips it silently until then. Codex's own ``hooks/list``
says which hooks it loaded and how each stands, so Dashpot neither reads the
approvals in ``config.toml`` nor recomputes the hash they hold, and it never
writes one (ADR 0175).
"""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import textwrap
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from pydantic import ConfigDict, Field, JsonValue, ValidationError

from ...core.commands import (
    CommandError,
    await_exit_unreaped,
    recording_command,
    stop_command,
)
from ...core.pydantic import LaxSequence, PublishedModel
from ...core.worktree_paths import same_path

# Codex 0.180.0 answers in under half a second; a first run also creates its
# databases, and another release may migrate them.
ANSWER_TIMEOUT_SECONDS = 10.0
# How long Codex has to exit by itself once its input closes, before it is
# told to: exiting by itself, it removes its own temporary files.
EXIT_GRACE_SECONDS = 2.0
# Codex's own messages are quoted, but one can run to several kilobytes.
QUOTED_WIDTH = 240
REVIEW = "review them with /hooks in Codex"
_ANSI_STYLE = re.compile(r"\x1b\[[0-9;]*m")
_INITIALIZE, _HOOKS_LIST = 1, 2


class _CodexAnswer(PublishedModel):
    """A part of what ``codex app-server`` writes, as far as Dashpot reads it."""

    # Codex says more than Dashpot reads, and a release may add to it.
    model_config = ConfigDict(extra="ignore")


class ListedHook(_CodexAnswer):
    """One hook Codex loaded, as far as Dashpot reads it."""

    event_name: str
    source_path: str
    enabled: bool
    trust_status: str
    matcher: str | None = None
    # ``None`` for a handler that is not a command, which is never Dashpot's.
    command: str | None = None


class _HookLoadError(_CodexAnswer):
    message: str


class _DirectoryHooks(_CodexAnswer):
    """The hooks Codex would run in one directory, and what kept others out."""

    hooks: LaxSequence[ListedHook]
    warnings: LaxSequence[str]
    errors: LaxSequence[_HookLoadError]


class _HooksListResult(_CodexAnswer):
    data: LaxSequence[_DirectoryHooks] = Field(min_length=1)


class _ResponseError(_CodexAnswer):
    message: str


class _ServerMessage(_CodexAnswer):
    """A line ``codex app-server`` writes: a response, a notification or a request."""

    id: int | str | None = None
    # Set on a notification or a request of Codex's own, never on a response.
    method: str | None = None
    result: JsonValue = None
    error: _ResponseError | None = None


@dataclass(frozen=True, slots=True)
class HooksListed:
    """Codex answered: every hook it loaded, and each warning or error it gave."""

    hooks: tuple[ListedHook, ...]
    problems: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HooksNotListed:
    """Codex could not be asked, so whether any hook is approved is unknown."""

    reason: str


# Asks the Codex on PATH about the hooks of one configuration directory.
HookProbe = Callable[[Path], HooksListed | HooksNotListed]


class _NoAnswer(CommandError):
    """Why ``codex app-server`` gave no answer Dashpot can use."""


def codex_hooks(home: Path) -> HooksListed | HooksNotListed:
    """List the hooks the ``codex`` on PATH loads from the configuration directory ``home``.

    It runs a short-lived ``codex app-server``, which Codex offers no lighter
    way to ask. With plugins enabled Codex would fetch their Git remotes as
    it starts, so they are disabled. Codex refreshes its own databases,
    system skills and helper links in ``home``, and cannot answer when it may
    not write there.
    """
    found = shutil.which("codex")
    if found is None:
        return HooksNotListed("no codex on PATH")
    args = [found, "app-server", "--disable", "plugins"]
    try:
        with recording_command(args) as record:
            result, returncode = _ask(args, home.absolute())
            record.exited(returncode)
    except _NoAnswer as exc:
        return HooksNotListed(str(exc))
    return HooksListed(
        hooks=tuple(hook for listed in result.data for hook in listed.hooks),
        problems=tuple(
            problem
            for listed in result.data
            for problem in (
                *listed.warnings,
                *(error.message for error in listed.errors),
            )
        ),
    )


def _codex_environment(home: Path) -> Mapping[str, str]:
    """This process's environment, with ``CODEX_HOME`` naming ``home``.

    Codex keeps an approval under the hooks file's path. It resolves links in
    a directory ``CODEX_HOME`` names, but not in its default ``~/.codex``, so
    naming a linked default would hide every approval given without the
    variable. The default is therefore left for Codex to find.
    """
    if not os.environ.get("CODEX_HOME") and home == Path.home() / ".codex":
        return os.environ
    return {**os.environ, "CODEX_HOME": str(home)}


def _ask(args: Sequence[str], home: Path) -> tuple[_HooksListResult, int]:
    """Run one app-server to its ``hooks/list`` answer, and leave nothing of it running."""
    try:
        # Opening the file fails where no temporary directory is writable, as
        # in a read-only sandbox.
        with (
            tempfile.TemporaryFile() as errors,
            subprocess.Popen(
                args,
                # Not where Dashpot runs, whose project may turn hooks off for
                # itself: the report is of the person's own configuration.
                cwd=home,
                env=_codex_environment(home),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errors,
                bufsize=0,
                start_new_session=True,
            ) as process,
        ):
            try:
                result = _Conversation(process, errors).hooks_list(home)
                assert process.stdin is not None
                process.stdin.close()
                # Left unreaped, so a helper Codex leaves behind can still be
                # stopped through its process group.
                await_exit_unreaped(process, EXIT_GRACE_SECONDS)
            finally:
                stop_command(process, group=True)
    except OSError as exc:
        raise _NoAnswer(f"could not run {args[0]}: {exc}") from exc
    return result, process.wait()


class _Conversation:
    """The JSON lines exchanged with one ``codex app-server``, under one deadline."""

    def __init__(self, process: subprocess.Popen[bytes], errors: IO[bytes]) -> None:
        assert process.stdin is not None and process.stdout is not None
        self._input = process.stdin
        self._output = process.stdout.fileno()
        self._errors = errors
        self._unread = b""
        self._deadline = time.monotonic() + ANSWER_TIMEOUT_SECONDS

    def hooks_list(self, directory: Path) -> _HooksListResult:
        """Codex's answer to ``hooks/list`` for one directory."""
        client: dict[str, JsonValue] = {"name": "dashpot", "version": "0"}
        self._send(
            {
                "id": _INITIALIZE,
                "method": "initialize",
                "params": {"clientInfo": client},
            }
        )
        self._answer(_INITIALIZE, "initialize")
        self._send({"method": "initialized"})
        self._send(
            {
                "id": _HOOKS_LIST,
                "method": "hooks/list",
                "params": {"cwds": [str(directory)]},
            }
        )
        answer = self._answer(_HOOKS_LIST, "hooks/list")
        try:
            return _HooksListResult.model_validate(answer)
        except ValidationError as exc:
            raise _NoAnswer(
                "Dashpot cannot read what codex answered to hooks/list"
            ) from exc

    def _send(self, message: Mapping[str, JsonValue]) -> None:
        # Codex may already have exited; reading its answer then says why.
        with suppress(BrokenPipeError):
            self._input.write(json.dumps(message).encode() + b"\n")

    def _answer(self, request: int, method: str) -> JsonValue:
        """The result of one request, past the notifications Codex sends beside it."""
        while True:
            try:
                message = _ServerMessage.model_validate_json(self._line())
            except ValidationError as exc:
                raise _NoAnswer(
                    "Dashpot cannot read what codex app-server wrote"
                ) from exc
            if message.method is not None or message.id != request:
                continue
            if message.error is not None:
                raise _NoAnswer(
                    f"codex refused {method}: {_quoted(message.error.message)}"
                )
            return message.result

    def _line(self) -> bytes:
        while b"\n" not in self._unread:
            remaining = self._deadline - time.monotonic()
            if (
                remaining <= 0
                or not select.select([self._output], [], [], remaining)[0]
            ):
                raise _NoAnswer(
                    "codex app-server did not answer within "
                    f"{ANSWER_TIMEOUT_SECONDS:g} seconds",
                    code="command-timed-out",
                )
            chunk = os.read(self._output, 65536)
            if not chunk:
                raise _NoAnswer(self._exit_reason())
            self._unread += chunk
        line, _, self._unread = self._unread.partition(b"\n")
        return line

    def _exit_reason(self) -> str:
        self._errors.seek(0)
        text = _ANSI_STYLE.sub("", self._errors.read().decode(errors="replace"))
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        # Codex ends with an ``Error:`` line; warnings can surround it.
        named = [line for line in lines if line.startswith("Error:")] or lines
        reason = f": {_quoted(named[-1])}" if named else ""
        return f"codex app-server exited without answering{reason}"


def _quoted(text: str) -> str:
    """Codex's own words on one line, cut short when they run long."""
    return textwrap.shorten(text, QUOTED_WIDTH, placeholder=" …")


@dataclass(frozen=True, slots=True)
class RegisteredHook:
    """One of Dashpot's handlers, as the hooks file registers it."""

    # The subscription's label, such as ``PostToolUse(EnterWorktree)``.
    label: str
    event: str
    matcher: str | None
    command: str

    def is_listed_as(self, listed: ListedHook, hooks_file: Path) -> bool:
        """Whether Codex loaded this handler as ``listed``.

        Codex may resolve a link in the configuration directory's path, but
        reports a hooks file that is itself a link by the link's own name. It
        lists no matcher for an event that takes none, whatever the file says.
        """
        source = Path(listed.source_path)
        return (
            listed.event_name == self.event[:1].lower() + self.event[1:]
            and (listed.matcher or None) == (self.matcher or None)
            and listed.command == self.command
            and source.name == hooks_file.name
            and same_path(source.parent, hooks_file.parent)
        )


def approval_report(
    registered: Sequence[RegisteredHook],
    hooks_file: Path,
    answer: HooksListed | HooksNotListed,
    *,
    changed: bool,
) -> list[str]:
    """Say which of Dashpot's registered hooks Codex skips, and what to do about it.

    ``changed`` says this command has just changed the hooks, so approval is
    needed even when Codex could not be asked. Hooks are called approved only
    when Codex said so of every one.
    """
    if isinstance(answer, HooksNotListed):
        advice = (
            f"; {REVIEW}, which skips a hook until it is approved" if changed else ""
        )
        return [
            "could not check whether the hooks are approved in Codex: "
            f"{answer.reason}{advice}"
        ]
    untrusted: set[str] = set()
    modified: set[str] = set()
    disabled: set[str] = set()
    absent: set[str] = set()
    unreadable: set[str] = set()
    for hook in registered:
        listed = [item for item in answer.hooks if hook.is_listed_as(item, hooks_file)]
        if not listed:
            absent.add(hook.label)
        for item in listed:
            if not item.enabled:
                disabled.add(hook.label)
            if item.trust_status == "untrusted":
                untrusted.add(hook.label)
            elif item.trust_status == "modified":
                modified.add(hook.label)
            elif item.trust_status not in ("trusted", "managed"):
                unreadable.add(f"{hook.label} ({item.trust_status!r})")
    messages = [
        f"{problem}: {', '.join(sorted(labels))}; {REVIEW}"
        for problem, labels in (
            ("hooks not approved in Codex, which skips them", untrusted),
            (
                "hooks changed since they were approved in Codex, which skips them",
                modified,
            ),
            ("hooks disabled in Codex, which skips them", disabled),
            ("hooks whose approval in Codex Dashpot cannot read", unreadable),
        )
        if labels
    ]
    if absent:
        reason = (
            f"Codex reports: {'; '.join(_quoted(each) for each in answer.problems)}"
            if answer.problems
            else "Codex gives no reason, so check whether 'hooks' is false under "
            f"[features] in {hooks_file.with_name('config.toml')}"
        )
        messages.append(
            f"hooks not loaded by Codex, which does not run them: "
            f"{', '.join(sorted(absent))}; {reason}"
        )
    return messages or ["every registered hook is approved in Codex"]

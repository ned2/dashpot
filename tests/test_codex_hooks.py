"""Whether Codex runs the hooks ``integrate codex`` registers (ADR 0175)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.event_log import unrecorded_event_log, use_event_log
from dashpot.core.harness_names import Harness
from dashpot.core.runtime_events import SpanEnded
from dashpot.sessions.integrate import (
    IncompleteIntegrationError,
    IntegrationEnvironment,
    codex_hooks,
    install_integration,
    install_integrations,
    integration,
    integration_presence,
    integration_status,
    refresh_integrations,
)
from dashpot.sessions.integrate.codex_hooks import (
    HooksListed,
    HooksNotListed,
    ListedHook,
)
from helpers import gone

FOLLOW_UP = "PostToolUse(collaborationfollowup_task|multi_agent_v1send_input)"
EVERY_LABEL = ", ".join(sorted(integration("codex").hook_labels))
APPROVED = "every registered hook is approved in Codex"
UNAPPROVED = (
    f"hooks not approved in Codex, which skips them: {EVERY_LABEL}; "
    "review them with /hooks in Codex"
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Codex's default configuration directory, in a home of the test's own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / ".codex"
    directory.mkdir()
    return directory


def publisher(tmp_path: Path, name: str = "bin") -> Path:
    command = tmp_path / name / "dashpot-codex-hook"
    command.parent.mkdir(exist_ok=True)
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    return command


class FakeCodex:
    """Lists a hooks file as Codex does, with the standing a test gives each event."""

    def __init__(self, **standing: dict[str, Any]) -> None:
        self.standing = standing
        self.asked: list[Path] = []
        # The hooks file as it stood at each question.
        self.contents: list[str] = []

    def __call__(self, home: Path) -> HooksListed:
        self.asked.append(home)
        # Codex resolves the directory CODEX_HOME names, but not hooks.json.
        source = home.resolve() / "hooks.json"
        self.contents.append(source.read_text())
        return HooksListed(
            tuple(
                ListedHook.model_validate(
                    {
                        "eventName": event[0].lower() + event[1:],
                        "sourcePath": str(source),
                        "matcher": group.get("matcher"),
                        "command": handler["command"],
                        "enabled": True,
                        "trustStatus": "trusted",
                    }
                    | self.standing.get(event, {})
                )
                for event, groups in json.loads(self.contents[-1])["hooks"].items()
                for group in groups
                for handler in group["hooks"]
            )
        )


def unapproved() -> FakeCodex:
    events = [*integration("codex").events, "PostToolUse"]
    return FakeCodex(**{event: {"trustStatus": "untrusted"} for event in events})


def answering(answer: HooksListed | HooksNotListed) -> IntegrationEnvironment:
    return IntegrationEnvironment(hook_probe=lambda home: answer)


def install(tmp_path: Path, home: Path, probe: FakeCodex) -> list[str]:
    return install_integration(
        "codex",
        home,
        command_path=publisher(tmp_path),
        environment=IntegrationEnvironment(hook_probe=probe),
    )


def status(home: Path, environment: IntegrationEnvironment) -> list[str]:
    return integration_status(
        "codex",
        home,
        state_dir=home.parent / "state",
        current=home.parent,
        environment=environment,
    )


def approval_lines(messages: Sequence[str]) -> list[str]:
    """The lines about whether Codex runs the hooks, each of which names Codex so."""
    return [
        line
        for line in messages
        if any(phrase in line for phrase in (" in Codex", " by Codex"))
    ]


def test_status_names_each_hook_codex_skips_and_why(tmp_path: Path, home: Path) -> None:
    install(tmp_path, home, FakeCodex())
    probe = FakeCodex(
        SessionStart={"trustStatus": "untrusted"},
        PostToolUse={"trustStatus": "untrusted"},
        Stop={"trustStatus": "modified"},
        Interrupt={"enabled": False},
    )

    messages = status(home, IntegrationEnvironment(hook_probe=probe))

    assert approval_lines(messages) == [
        f"hooks not approved in Codex, which skips them: {FOLLOW_UP}, SessionStart; "
        "review them with /hooks in Codex",
        "hooks changed since they were approved in Codex, which skips them: Stop; "
        "review them with /hooks in Codex",
        "hooks disabled in Codex, which skips them: Interrupt; "
        "review them with /hooks in Codex",
    ]
    assert probe.asked == [home]


def test_a_hook_both_disabled_and_unapproved_is_named_for_each(
    tmp_path: Path, home: Path
) -> None:
    install(tmp_path, home, FakeCodex())
    probe = FakeCodex(Stop={"trustStatus": "untrusted", "enabled": False})

    lines = approval_lines(status(home, IntegrationEnvironment(hook_probe=probe)))

    assert [line.split(";")[0] for line in lines] == [
        "hooks not approved in Codex, which skips them: Stop",
        "hooks disabled in Codex, which skips them: Stop",
    ]


@pytest.mark.parametrize("trust", ["trusted", "managed"])
def test_status_calls_the_hooks_approved_when_codex_says_so_of_every_one(
    tmp_path: Path, home: Path, trust: str
) -> None:
    install(tmp_path, home, FakeCodex())
    probe = FakeCodex(Stop={"trustStatus": trust})

    messages = status(home, IntegrationEnvironment(hook_probe=probe))

    assert approval_lines(messages) == [APPROVED]


@pytest.mark.parametrize("listed_matcher", [None, ""])
def test_a_hook_under_an_empty_matcher_is_found_however_codex_lists_it(
    tmp_path: Path, home: Path, listed_matcher: str | None
) -> None:
    """``integrate`` leaves the matcher; Codex drops it for an event that takes none."""
    install(tmp_path, home, FakeCodex())
    document = json.loads((home / "hooks.json").read_text())
    document["hooks"]["Stop"][0]["matcher"] = ""
    (home / "hooks.json").write_text(json.dumps(document))

    messages = install(tmp_path, home, FakeCodex(Stop={"matcher": listed_matcher}))

    assert json.loads((home / "hooks.json").read_text()) == document
    assert approval_lines(messages) == [APPROVED]


def test_a_trust_status_dashpot_does_not_know_is_not_read_as_approved(
    tmp_path: Path, home: Path
) -> None:
    install(tmp_path, home, FakeCodex())
    probe = FakeCodex(Stop={"trustStatus": "expired"})

    messages = status(home, IntegrationEnvironment(hook_probe=probe))

    assert approval_lines(messages) == [
        "hooks whose approval in Codex Dashpot cannot read: Stop ('expired'); "
        "review them with /hooks in Codex"
    ]


def test_hooks_codex_does_not_list_are_reported_with_what_codex_said(
    tmp_path: Path, home: Path
) -> None:
    install(tmp_path, home, FakeCodex())

    messages = status(
        home, answering(HooksListed((), ("failed to parse\nhooks config", "and more")))
    )

    assert approval_lines(messages) == [
        f"hooks not loaded by Codex, which does not run them: {EVERY_LABEL}; "
        "Codex reports: failed to parse hooks config; and more"
    ]


def test_hooks_codex_does_not_list_without_a_reason_name_the_setting_to_check(
    tmp_path: Path, home: Path
) -> None:
    install(tmp_path, home, FakeCodex())

    messages = status(home, answering(HooksListed(())))

    assert approval_lines(messages) == [
        f"hooks not loaded by Codex, which does not run them: {EVERY_LABEL}; Codex "
        "gives no reason, so check whether 'hooks' is false under [features] in "
        f"{home / 'config.toml'}"
    ]


@pytest.mark.parametrize(
    "difference",
    [
        {"sourcePath": "/elsewhere/hooks.json"},
        {"sourcePath": "config.toml"},
        {"eventName": "subagentStop"},
        {"matcher": "Bash"},
        {"command": "/another/dashpot-codex-hook"},
        {"command": None},
    ],
    ids=["directory", "file", "event", "matcher", "command", "no-command"],
)
def test_another_hook_does_not_stand_in_for_dashpots(
    tmp_path: Path, home: Path, difference: dict[str, Any]
) -> None:
    install(tmp_path, home, FakeCodex())
    if difference.get("sourcePath") == "config.toml":
        difference = {"sourcePath": str(home / "config.toml")}

    messages = status(
        home, IntegrationEnvironment(hook_probe=FakeCodex(Stop=difference))
    )

    [line] = approval_lines(messages)
    assert line.startswith("hooks not loaded by Codex, which does not run them: Stop;")


@pytest.mark.parametrize("linked", ["directory", "hooks file"])
def test_hooks_are_matched_through_a_linked_configuration(
    tmp_path: Path, home: Path, linked: str
) -> None:
    """Codex resolves a linked directory in what it reports, not a linked file."""
    real = tmp_path / "dotfiles"
    if linked == "directory":
        home.rename(real)
        home.symlink_to(real)
    else:
        real.mkdir()
        (real / "codex-hooks.json").write_text("{}")
        (home / "hooks.json").symlink_to(real / "codex-hooks.json")

    messages = install(tmp_path, home, FakeCodex())

    assert messages[-1] == APPROVED


def test_integrate_asks_once_the_hooks_are_written_and_says_approval_is_needed(
    tmp_path: Path, home: Path
) -> None:
    probe = unapproved()

    messages = install(tmp_path, home, probe)

    assert messages[-1] == UNAPPROVED
    assert probe.contents == [(home / "hooks.json").read_text()]


def test_integrate_reports_missing_approval_when_it_changed_nothing(
    tmp_path: Path, home: Path
) -> None:
    install(tmp_path, home, FakeCodex())

    messages = install(tmp_path, home, unapproved())

    assert messages[0].startswith("Codex lifecycle hooks already installed")
    assert messages[-1] == UNAPPROVED


@pytest.mark.parametrize("named", [True, False], ids=["named", "installed"])
def test_a_command_across_harnesses_reports_approval_without_failing(
    tmp_path: Path, home: Path, named: bool
) -> None:
    install(tmp_path, home, FakeCodex())
    environment = IntegrationEnvironment(hook_probe=unapproved())
    commands: dict[Harness, Path] = {"codex": publisher(tmp_path)}

    reports = (
        install_integrations(["codex"], command_paths=commands, environment=environment)
        if named
        else refresh_integrations(command_paths=commands, environment=environment)
    )

    [report] = [report for report in reports if report.harness == "codex"]
    assert (report.outcome, report.error) == ("installed", None)
    assert report.messages[-1] == UNAPPROVED
    assert (
        integration_presence("codex", home, environment=environment).state
        == "integrated"
    )


def test_an_incomplete_installation_still_reports_approval(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hooks are written before the skill whose write fails (ADR 0110)."""

    def disk_full(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(
        "dashpot.sessions.integrate.skill_copies.replace_atomically", disk_full
    )
    with pytest.raises(IncompleteIntegrationError) as incomplete:
        install(tmp_path, home, unapproved())

    assert incomplete.value.messages[0].startswith("installed Codex lifecycle hooks")
    assert incomplete.value.messages[-1] == UNAPPROVED


def test_an_unanswered_check_says_so_and_asks_for_review_after_a_change(
    tmp_path: Path, home: Path
) -> None:
    environment = answering(HooksNotListed("no codex on PATH"))
    unchecked = (
        "could not check whether the hooks are approved in Codex: no codex on PATH"
    )

    def run(name: str) -> str:
        return install_integration(
            "codex",
            home,
            command_path=publisher(tmp_path, name),
            environment=environment,
        )[-1]

    review = (
        "; review them with /hooks in Codex, which skips a hook until it is approved"
    )
    assert run("bin") == unchecked + review
    assert run("bin") == unchecked
    # A publisher bound at another path is another definition to approve.
    assert run("tool") == unchecked + review
    assert approval_lines(status(home, environment)) == [unchecked]


def test_codex_is_not_asked_while_no_dashpot_hook_is_registered(
    tmp_path: Path, home: Path
) -> None:
    probe = FakeCodex()
    environment = IntegrationEnvironment(hook_probe=probe)

    status(home, environment)
    (home / "hooks.json").write_text(
        '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}'
    )
    status(home, environment)

    assert probe.asked == []


def test_codex_is_not_asked_about_another_harness(tmp_path: Path) -> None:
    claude = tmp_path / ".claude"
    claude.mkdir()
    command = tmp_path / "dashpot-claude-code-hook"
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    probe = FakeCodex()
    environment = IntegrationEnvironment(
        hook_probe=probe, environ={"CLAUDE_CONFIG_DIR": str(claude)}
    )

    messages = install_integration(
        "claude-code", claude, command_path=command, environment=environment
    )

    assert probe.asked == []
    assert approval_lines(messages) == []


# What the stand-in for the real ``codex`` does, by mode. It records how it
# was run beside itself, then speaks the app-server's JSON lines.
STAND_IN = """
import json, os, subprocess, sys, time
from pathlib import Path

here = Path(__file__).parent
mode = (here / "mode").read_text()
messages = []

def record():
    (here / "run.json").write_text(json.dumps({
        "argv": sys.argv[1:], "cwd": os.getcwd(), "pid": os.getpid(),
        "CODEX_HOME": os.environ.get("CODEX_HOME"), "messages": messages,
    }))

def write(message):
    text = message if isinstance(message, str) else json.dumps(message)
    sys.stdout.write(text + "\\n")
    sys.stdout.flush()

def read():
    messages.append(json.loads(sys.stdin.readline()))
    record()

record()
if mode == "exits":
    sys.stderr.write("WARNING: before\\n")
    sys.stderr.write("\\x1b[31mError: cannot open " + "state " * 99 + "\\nafter\\n")
    sys.exit(1)
if mode == "exits silently":
    sys.exit(1)
if mode in ("hangs", "leaves a helper"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    (here / "child").write_text(str(child.pid))
if mode == "hangs":
    time.sleep(60)
read()
if mode == "unreadable":
    write("not json")
    time.sleep(60)
write({"method": "configWarning", "params": {"summary": "x"}})
write({"id": 1, "result": {"userAgent": "codex"}})
read()
read()
if mode == "refuses":
    message = "unknown variant `hooks/list`, " + "expected " * 99
    write({"id": 2, "error": {"code": -32600, "message": message}})
elif mode == "unknown shape":
    write({"id": 2, "result": {"data": []}})
else:
    # A request of Codex's own may carry the same id.
    write({"id": 2, "method": "item/tool/call", "params": {}})
    write({"id": 2, "result": {"data": [{
        "cwd": "/", "warnings": ["a warning"],
        "errors": [{"path": "/", "message": "an error"}],
        "hooks": [
            {"eventName": "stop", "sourcePath": "/h/hooks.json", "enabled": True,
             "trustStatus": "trusted", "matcher": None, "command": "x",
             "handlerType": "command", "added": "later"},
            {"eventName": "stop", "sourcePath": "/h/hooks.json", "enabled": True,
             "trustStatus": "trusted", "handlerType": "prompt"},
        ],
    }]}})
if mode == "lingers":
    time.sleep(60)
sys.stdin.read()
(here / "exited").touch()
"""


@dataclasses.dataclass(frozen=True)
class StandIn:
    """A ``codex`` on PATH that answers as its mode says."""

    directory: Path

    def mode(self, mode: str) -> None:
        (self.directory / "mode").write_text(mode)

    @property
    def run(self) -> dict[str, Any]:
        return json.loads((self.directory / "run.json").read_text())


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StandIn:
    directory = tmp_path / "stand-in"
    directory.mkdir()
    server = directory / "server.py"
    server.write_text(STAND_IN)
    codex = directory / "codex"
    codex.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{server}" "$@"\n')
    codex.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    stand_in = StandIn(directory)
    stand_in.mode("answers")
    return stand_in


def not_listed(home: Path) -> str:
    """Why Codex gave no answer, asked with an Event Log current as in a command."""
    log = unrecorded_event_log(keep_recent=10)
    with use_event_log(log):
        answer = codex_hooks.codex_hooks(home)
    assert isinstance(answer, HooksNotListed)
    [ended] = [event.body for event in log.recent_events()]
    assert isinstance(ended, SpanEnded) and ended.error_type
    return answer.reason


def has_exited(pid: int) -> bool:
    """Whether a process Dashpot started has ended and been reaped."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def helper_exits(stand_in: StandIn) -> bool:
    """Whether the child the stand-in started soon ends, far short of its minute."""
    child = int((stand_in.directory / "child").read_text())
    deadline = time.monotonic() + 5
    while not gone(child) and time.monotonic() < deadline:
        time.sleep(0.01)
    return gone(child)


def test_the_probe_asks_a_short_lived_app_server_without_plugins(
    home: Path, stand_in: StandIn
) -> None:
    answer = codex_hooks.codex_hooks(home)

    hook = ListedHook(
        event_name="stop",
        source_path="/h/hooks.json",
        enabled=True,
        trust_status="trusted",
        command="x",
    )
    assert answer == HooksListed(
        (hook, hook.model_copy(update={"command": None})), ("a warning", "an error")
    )
    assert stand_in.run["argv"] == ["app-server", "--disable", "plugins"]
    assert Path(stand_in.run["cwd"]) == home.resolve()
    assert [message["method"] for message in stand_in.run["messages"]] == [
        "initialize",
        "initialized",
        "hooks/list",
    ]
    assert stand_in.run["messages"][2]["params"] == {"cwds": [str(home)]}
    # It exited by itself once its input closed, so it could tidy up.
    assert (stand_in.directory / "exited").exists()
    assert has_exited(stand_in.run["pid"])


@pytest.mark.parametrize(
    ("variable", "directory", "expected"),
    [
        (None, ".codex", None),
        ("", ".codex", ""),
        ("{root}/.codex", ".codex", "{root}/.codex"),
        ("{root}/other", "other", "{root}/other"),
        (None, "other", "{root}/other"),
    ],
    ids=["default", "empty", "names-the-default", "names-another", "directory-given"],
)
def test_codex_home_names_the_directory_unless_codex_finds_its_default(
    tmp_path: Path,
    home: Path,
    stand_in: StandIn,
    monkeypatch: pytest.MonkeyPatch,
    variable: str | None,
    directory: str,
    expected: str | None,
) -> None:
    """Codex keys approvals differently for a linked default the variable names."""
    (tmp_path / directory).mkdir(exist_ok=True)
    if variable is not None:
        monkeypatch.setenv("CODEX_HOME", variable.format(root=tmp_path))

    codex_hooks.codex_hooks(tmp_path / directory)

    assert stand_in.run["CODEX_HOME"] == (
        None if expected is None else expected.format(root=tmp_path)
    )


def test_a_relative_codex_home_is_made_absolute(
    tmp_path: Path, home: Path, stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CODEX_HOME", ".codex")

    codex_hooks.codex_hooks(Path(".codex"))

    assert Path(stand_in.run["CODEX_HOME"]).is_absolute()
    assert Path(stand_in.run["CODEX_HOME"]).samefile(home)


def test_no_codex_on_path_is_no_answer(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)

    assert codex_hooks.codex_hooks(home) == HooksNotListed("no codex on PATH")


def test_a_codex_that_cannot_be_run_is_no_answer(home: Path, stand_in: StandIn) -> None:
    (stand_in.directory / "codex").write_bytes(b"\x00not a program")

    reason = not_listed(home)

    assert reason.startswith(f"could not run {stand_in.directory / 'codex'}: ")


def test_no_writable_temporary_directory_is_no_answer(
    home: Path, stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse() -> None:
        raise FileNotFoundError(2, "No usable temporary directory found")

    monkeypatch.setattr(tempfile, "TemporaryFile", refuse)

    reason = not_listed(home)

    assert reason.startswith(f"could not run {stand_in.directory / 'codex'}: ")
    assert reason.endswith("No usable temporary directory found")


def test_a_codex_that_exits_is_no_answer_and_its_error_is_quoted_short(
    home: Path, stand_in: StandIn
) -> None:
    stand_in.mode("exits")

    reason = not_listed(home)

    assert reason.startswith(
        "codex app-server exited without answering: Error: cannot open state state"
    )
    assert reason.endswith(" …")
    assert len(reason) < 300


def test_integrate_and_status_report_in_full_when_a_recorded_check_has_no_answer(
    tmp_path: Path, home: Path, stand_in: StandIn
) -> None:
    stand_in.mode("exits silently")
    unchecked = (
        "could not check whether the hooks are approved in Codex: "
        "codex app-server exited without answering"
    )

    with use_event_log(unrecorded_event_log()):
        installed = install_integration("codex", home, command_path=publisher(tmp_path))
        reported = status(home, IntegrationEnvironment())

    assert installed[-1].startswith(unchecked)
    assert unchecked in reported
    assert any(
        line.startswith("Agent Session identity claimed here") for line in reported
    )


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("exits silently", "codex app-server exited without answering"),
        ("unreadable", "Dashpot cannot read what codex app-server wrote"),
        ("unknown shape", "Dashpot cannot read what codex answered to hooks/list"),
    ],
)
def test_an_answer_dashpot_cannot_use_is_no_answer(
    home: Path, stand_in: StandIn, mode: str, reason: str
) -> None:
    stand_in.mode(mode)

    assert not_listed(home) == reason
    assert has_exited(stand_in.run["pid"])


def test_a_codex_without_the_call_is_no_answer(home: Path, stand_in: StandIn) -> None:
    stand_in.mode("refuses")

    reason = not_listed(home)

    assert reason.startswith("codex refused hooks/list: unknown variant `hooks/list`")
    assert reason.endswith(" …")


def test_a_codex_that_hangs_is_stopped_with_what_it_started(
    home: Path, stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in.mode("hangs")
    monkeypatch.setattr(codex_hooks, "ANSWER_TIMEOUT_SECONDS", 5.0)

    assert not_listed(home) == "codex app-server did not answer within 5 seconds"

    assert has_exited(stand_in.run["pid"])
    assert helper_exits(stand_in)


def test_a_helper_codex_leaves_behind_its_answer_is_stopped(
    home: Path, stand_in: StandIn
) -> None:
    stand_in.mode("leaves a helper")

    assert isinstance(codex_hooks.codex_hooks(home), HooksListed)

    # Codex itself was left to exit; only its helper was stopped.
    assert (stand_in.directory / "exited").exists()
    assert helper_exits(stand_in)


def test_a_codex_that_outlives_its_answer_is_stopped(
    home: Path, stand_in: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in.mode("lingers")
    monkeypatch.setattr(codex_hooks, "EXIT_GRACE_SECONDS", 0.05)

    assert isinstance(codex_hooks.codex_hooks(home), HooksListed)

    assert has_exited(stand_in.run["pid"])
    assert not (stand_in.directory / "exited").exists()

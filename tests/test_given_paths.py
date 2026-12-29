"""A path from an option, a variable or a setting, refused by name when unusable.

``~nosuchuser`` names a user no test machine has, so expanding it fails as a
mistyped home directory does.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest import mock

import pytest

from dashpot import cli, composition, hook
from dashpot.core.errors import DashpotError
from dashpot.core.event_log_files import event_log_directories
from dashpot.core.given_paths import (
    GivenPathError,
    expand_given_path,
    resolve_given_path,
)
from dashpot.event_logs import LEVEL_VARIABLE, event_level, route_event_log
from dashpot.project.settings import Settings, SettingsError, load_settings
from dashpot.repository.change_review import ChangeReviewError
from dashpot.repository.worktree_launcher import LauncherConfiguration
from dashpot.repository.worktrees.create import resolve_worktree_root
from dashpot.sessions.session_panes import SessionPaneError, tmux_pane_switcher
from dashpot.ui import launch
from dashpot.ui.key_actions import DEFAULT_KEYS
from factories import WORKTREE_PROTOCOL_ISSUES, agent_run, dashpot_project

UNKNOWN = "~nosuchuser/x"
REASON = "cannot be resolved: Could not determine home directory."
# A line break and a terminal's own escape beside the fault.
HOSTILE = "~nosuchuser/a\n\x1b[2Jb"
SHOWN_HOSTILE = r"'~nosuchuser/a\n\x1b[2Jb'"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A configured Project, which is also the working directory."""
    root = dashpot_project(tmp_path / "project", issues=WORKTREE_PROTOCOL_ISSUES)
    monkeypatch.chdir(root)
    return root


# --- The helper -------------------------------------------------------------


def test_a_given_path_is_expanded_and_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")

    assert expand_given_path("~/link", "--x") == tmp_path / "link"
    assert expand_given_path("link", "--x") == Path("link")
    assert resolve_given_path("~/link", "--x") == tmp_path / "real"
    assert resolve_given_path("link", "--x", base=tmp_path) == tmp_path / "real"
    monkeypatch.chdir(tmp_path)
    assert resolve_given_path(Path("link"), "--x") == tmp_path / "real"


@pytest.mark.parametrize(
    ("given", "shown", "reason"),
    [
        (UNKNOWN, "'~nosuchuser/x'", "Could not determine home directory."),
        (HOSTILE, SHOWN_HOSTILE, "Could not determine home directory."),
        # The user's name itself is one no lookup accepts.
        ("~a\0b/x", r"'~a\x00b/x'", "null"),
        ("/a\0b", r"'/a\x00b'", "null character"),
    ],
)
def test_an_unusable_path_is_refused_by_name_on_one_line(
    given: str, shown: str, reason: str
) -> None:
    class Refused(DashpotError):
        pass

    with pytest.raises(GivenPathError) as refusal:
        resolve_given_path(given, "--x")
    message = str(refusal.value)
    assert message.startswith(f"--x {shown} cannot be resolved: ")
    assert reason in message
    assert message.isprintable()

    with pytest.raises(Refused, match="cannot be resolved"):
        resolve_given_path(given, "--x", error=Refused)


# --- Command-line options ---------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "named"),
    [
        (["--json", "--workspace"], "--workspace"),
        (["--json", "--config"], "--config"),
        (["--json", "--state-dir"], "--state-dir"),
        (["--workspace"], "--workspace"),
        (["worktree", "check"], "Worktree path"),
        (["worktree", "remove"], "Worktree path"),
        (
            ["worktree", "create", "35", "--dry-run", "--worktree-root"],
            "--worktree-root",
        ),
        (
            ["preflight", "codex", "--profile", "p", "--worktree-root"],
            "--worktree-root",
        ),
        (["work", "relocate"], "Worktree path"),
        (["work", "assign", "35", "--worker", "agent-1", "--worktree"], "--worktree"),
    ],
    ids=lambda value: " ".join(value) if isinstance(value, list) else None,
)
@pytest.mark.parametrize(
    ("given", "shown"), [(UNKNOWN, repr(UNKNOWN)), (HOSTILE, SHOWN_HOSTILE)]
)
def test_a_path_option_naming_an_unknown_user_is_refused_on_one_line(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    named: str,
    given: str,
    shown: str,
) -> None:
    assert cli.main([*arguments, given]) == 2

    captured = capsys.readouterr()
    assert captured.err == f"dashpot: {named} {shown} {REASON}\n"
    assert captured.out == ""


def test_a_named_workspace_is_refused_by_its_path(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--json", "--workspace", f"mine={UNKNOWN}"]) == 2
    assert capsys.readouterr().err == f"dashpot: --workspace {UNKNOWN!r} {REASON}\n"


# --- Variables and settings -------------------------------------------------


def test_a_worktree_root_variable_naming_an_unknown_user_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DASHPOT_WORKTREE_ROOT", UNKNOWN)

    assert cli.main(["worktree", "create", "35", "--dry-run"]) == 2
    assert (
        capsys.readouterr().err == f"dashpot: DASHPOT_WORKTREE_ROOT {UNKNOWN!r} "
        f"{REASON}\n"
    )


def test_a_worktree_root_setting_naming_an_unknown_user_is_refused_as_settings(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = tmp_path / "config" / "dashpot" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(f"worktree_root = '{UNKNOWN}'\nevent_level = 'full'\n")

    with pytest.raises(SettingsError) as refusal:
        load_settings()
    assert str(refusal.value) == f"{path} worktree_root {UNKNOWN!r} {REASON}"

    assert cli.main(["worktree", "create", "35", "--dry-run"]) == 2
    assert capsys.readouterr().err == f"dashpot: {refusal.value}\n"


def test_a_worktree_root_setting_holding_a_nul_is_refused_where_it_is_used(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('worktree_root = "/a\\u0000b"\n')

    with pytest.raises(GivenPathError) as refusal:
        resolve_worktree_root(tmp_path, None, {}, load_settings(path))
    assert str(refusal.value).startswith(
        r"worktree_root setting '/a\x00b' cannot be resolved: "
    )
    # Another source decides before the setting is reached.
    chosen = resolve_worktree_root(tmp_path, tmp_path, {}, load_settings(path))
    assert chosen == (tmp_path, "--worktree-root")
    assert resolve_worktree_root(tmp_path, None, {}, Settings())[1] == "default-sibling"


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["worktree", "create", "35", "--dry-run"], ""),
        (["worktree", "check"], "cannot tell which Repository Anchors to protect: "),
    ],
    ids=["create", "check"],
)
def test_a_configuration_directory_of_an_unknown_user_is_refused_by_a_command(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    said: str,
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", UNKNOWN)

    assert cli.main(arguments) == 2
    assert (
        capsys.readouterr().err
        == f"dashpot: {said}XDG_CONFIG_HOME {UNKNOWN!r} {REASON}\n"
    )


def test_outside_a_project_an_unknown_users_inventory_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Nothing else says what to observe, so there is no view to keep up.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", UNKNOWN)

    assert cli.main(["--json"]) == 2
    assert capsys.readouterr().err == f"dashpot: XDG_CONFIG_HOME {UNKNOWN!r} {REASON}\n"


def test_an_unknown_users_state_directory_leaves_no_machine_local_event_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", UNKNOWN)

    # What only records or reads goes on without the fallback.
    assert route_event_log(tmp_path) is None
    assert event_log_directories(()) == ()
    # What would remove from it says why it cannot.
    assert cli.main(["events", "remove", "--before", "2026-09-01"]) == 2
    assert capsys.readouterr().err == f"dashpot: XDG_STATE_HOME {UNKNOWN!r} {REASON}\n"


# --- The passive view -------------------------------------------------------


@pytest.mark.parametrize("variable", ["XDG_STATE_HOME", "DASHPOT_STATE_DIR"])
def test_a_snapshot_reports_an_unknown_users_state_directory(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
) -> None:
    monkeypatch.setenv(variable, UNKNOWN)

    assert cli.main(["--json"]) == 0

    snapshot = json.loads(capsys.readouterr().out)
    assert [item["projectId"] for item in snapshot["projects"]] == ["project:test"]
    assert f"Cannot observe Agent Runs: {variable} {UNKNOWN!r} {REASON}" in [
        diagnostic["message"] for diagnostic in snapshot["diagnostics"]
    ]


def launched_with(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Open the dashboard on the working directory, returning what it was given."""
    monkeypatch.setattr(composition, "create_query_sources", lambda *_: {})
    with mock.patch.object(launch, "DashpotApp") as app:
        app.return_value.return_code = 0
        assert cli.main([]) == 0
    return dict(app.call_args.kwargs)


def test_the_dashboard_opens_on_an_unknown_users_configuration_directory(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", UNKNOWN)
    monkeypatch.setenv("TMUX", "socket")
    said = f"XDG_CONFIG_HOME {UNKNOWN!r} {REASON}"

    given = launched_with(monkeypatch)

    configuration = given["launcher_configuration"]
    assert isinstance(configuration, LauncherConfiguration)
    assert configuration.opener is None
    (diagnostic,) = configuration.diagnostics
    assert (diagnostic.source, diagnostic.code) == ("settings", "settings-read")
    assert (diagnostic.severity, diagnostic.message) == ("error", said)
    assert given["refresh_seconds"] == composition.DEFAULT_REFRESH_SECONDS
    assert given["effective_keys"] == DEFAULT_KEYS
    reviewer = given["reviewer"]
    assert callable(reviewer)
    with pytest.raises(ChangeReviewError) as refused:
        reviewer(project)
    assert str(refused.value) == said


def test_the_dashboard_opens_on_an_unknown_users_state_directory(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", UNKNOWN)

    assert "pane_shower" in launched_with(monkeypatch)

    # Only the key that needs the directory is refused, with the reason.
    show = tmux_pane_switcher({"TMUX": "socket", "TMUX_PANE": "%0"}, 1)
    with pytest.raises(SessionPaneError, match="Cannot read which session") as refused:
        show(agent_run("run-1", harness="opencode"))
    assert f"XDG_STATE_HOME {UNKNOWN!r} {REASON}" in str(refused.value)


# --- The hook publisher -----------------------------------------------------


@pytest.mark.parametrize("entry_point", ["main", "claude_code_main"])
@pytest.mark.parametrize(
    ("variable", "code"),
    # A bad store fails the hook; bad settings only leave the default level.
    [("XDG_STATE_HOME", 1), ("DASHPOT_STATE_DIR", 1), ("XDG_CONFIG_HOME", 0)],
)
def test_a_hook_meeting_an_unknown_user_never_blocks_its_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    entry_point: str,
    variable: str,
    code: int,
) -> None:
    # Without a level in the environment, the hook reads the settings.
    monkeypatch.delenv(LEVEL_VARIABLE)
    monkeypatch.setenv(variable, UNKNOWN)
    event = {"session_id": "s1", "hook_event_name": "Stop", "cwd": str(tmp_path)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))

    # Never 2, which would have Claude Code refuse the action.
    assert getattr(hook, entry_point)() == code

    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == code


@pytest.mark.parametrize("variable", ["XDG_STATE_HOME", "DASHPOT_STATE_DIR"])
def test_a_hook_that_cannot_find_its_store_names_the_variable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
) -> None:
    monkeypatch.setenv(variable, UNKNOWN)
    event = {"session_id": "s1", "hook_event_name": "Stop", "cwd": str(tmp_path)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))

    assert hook.claude_code_main() == 1
    assert (
        capsys.readouterr().err
        == f"dashpot Claude Code hook: {variable} {UNKNOWN!r} {REASON}\n"
    )


def test_a_hook_reads_no_level_from_an_unknown_users_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(LEVEL_VARIABLE)
    monkeypatch.setenv("XDG_CONFIG_HOME", UNKNOWN)

    assert event_level() == "standard"

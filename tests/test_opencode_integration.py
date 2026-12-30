"""``dashpot integrate opencode``: the managed plugin, its skill, and its status.

The plugin and its status follow ADR 0079; the releases it refuses, warns
about and reports follow ADR 0090.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from dashpot.core.harness_names import ACCEPTED_RELEASES, Harness
from dashpot.sessions.integrate import (
    BUNDLED_SKILL_VERSION,
    ISSUE_WORK_SKILL,
    IncompleteIntegrationError,
    IncompleteRemovalError,
    IntegrationEnvironment,
    IntegrationError,
    configuration_directory,
    install_integration,
    integration,
    integration_presence,
    integration_status,
    integrations_status,
    refresh_integrations,
    remove_integration,
    skill_directory,
    user_skills_directory,
)
from dashpot.sessions.integrate.harness import has_update
from dashpot.sessions.integrate.opencode_plugin import (
    render_plugin,
    render_terminal_plugin,
)
from dashpot.sessions.integrate.releases import VersionProbe
from dashpot.sessions.processes import (
    ProcessAbsent,
    ProcessIdentity,
    ProcessObservation,
    ProcessPresent,
    ProcessUnobservable,
)
from test_integrate import environment_publisher, linked_worktree

ACCEPTED = ACCEPTED_RELEASES["opencode"]
# How a report ends the line of a v2 release on PATH.
ELSEWHERE = "; a running session may use another"


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every harness's user directories inside the test's own directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return home


@pytest.fixture(autouse=True)
def opencode_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put an ``opencode`` that reports the last verified release first on PATH."""
    binary = tmp_path / "opencode-bin" / "opencode"
    binary.parent.mkdir()
    reports(binary, f"opencode v{ACCEPTED}")
    monkeypatch.setenv("PATH", f"{binary.parent}:{os.environ.get('PATH', '')}")
    return binary


def reports(binary: Path, version: str) -> None:
    binary.write_text(f"#!/bin/sh\necho '{version}'\n")
    binary.chmod(0o755)


def opencode_home(root: Path) -> Path:
    home = root / "config" / "opencode"
    home.mkdir(parents=True, exist_ok=True)
    return home


def helper(root: Path) -> Path:
    command = root / "bin" / "dashpot-opencode-hook"
    command.parent.mkdir(parents=True, exist_ok=True)
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    return command


def plugin_file(home: Path) -> Path:
    return home / "plugins" / "dashpot.js"


def terminal_plugin_file(home: Path) -> Path:
    return home / "plugins" / "dashpot-tui" / "tui.js"


def status(
    home: Path,
    tmp_path: Path,
    *,
    environ: Mapping[str, str] | None = None,
    version_probe: VersionProbe = lambda _harness: f"opencode v{ACCEPTED}",
    lookup: Callable[[int], ProcessObservation] = ProcessAbsent,
) -> list[str]:
    return integration_status(
        "opencode",
        home,
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=IntegrationEnvironment(
            lookup=lookup, environ=environ or {}, version_probe=version_probe
        ),
    )


def test_the_default_home_is_opencodes_global_configuration_directory(
    _home: Path, tmp_path: Path
) -> None:
    spec = integration("opencode")
    assert configuration_directory(spec, {}).path == _home / ".config" / "opencode"
    environ = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    home = configuration_directory(spec, environ).path
    assert home == tmp_path / "xdg" / "opencode"
    assert user_skills_directory(spec, environ) == home / "skills"
    assert skill_directory(spec, home, ISSUE_WORK_SKILL, environ) == (
        home / "skills" / "dashpot-issue-work"
    )


def test_install_writes_the_plugin_bound_to_the_helper_and_the_skill(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    command = helper(tmp_path)

    messages = install_integration("opencode", home, command_path=command)

    installed = plugin_file(home).read_text()
    assert installed == render_plugin(command)
    assert installed.startswith("// dashpot-managed-plugin: opencode\n")
    assert f"const HELPER = {json.dumps(str(command))};" in installed
    assert "__DASHPOT_OPENCODE_HELPER__" not in installed
    skill = home / "skills" / "dashpot-issue-work"
    text = (skill / "SKILL.md").read_text()
    assert ISSUE_WORK_SKILL.marker in text
    # A root session moves itself into the Worktree and back to the main
    # Worktree once its run has stopped (ADR 0094), and hands the work to a
    # new session there only when the move fails.
    assert "Move the session to the Repository's main Worktree" in text
    dispatch = (skill / "references" / "dispatch.md").read_text()
    assert 'tools.opencode.session.move({ directory: "<worktree-path>" })' in dispatch
    assert "`tools.opencode.session_move` before OpenCode 2.4.0" in dispatch
    assert "the result is a request, not evidence" in dispatch
    assert "<dashpot> integrate opencode --status" in dispatch
    assert "A Sub-agent moves no session" in dispatch
    assert "opencode <worktree-path> --prompt" in dispatch
    # The move applies when its step ends, so it is alone in that step and
    # nothing runs in the Worktree before the next step confirms it.
    flowed_dispatch = " ".join(dispatch.split())
    assert (
        "with the exact absolute path and no `sessionID`, alone: no other code "
        "in that `execute` and no other tool call in the same step"
    ) in flowed_dispatch
    assert (
        "Until then, run no `work` command and none of the Issue's work in the "
        "Worktree."
    ) in flowed_dispatch
    assert (
        "The move has failed when the tool fails or is unknown, the user "
        "declines it, or step 3 does not confirm it."
    ) in flowed_dispatch
    # Only a session on the shared service moves itself; any other mode
    # hands off as after a failed move, without trying it (ADR 0108).
    assert (
        "A session moves itself only on the user's shared OpenCode service"
    ) in flowed_dispatch
    assert (
        "move only when it reads `shared-service`. On `standalone` or `unknown`, "
        "make no move."
    ) in flowed_dispatch
    assert (
        "A session whose Host Process mode is not `shared-service` hands off the "
        "same way without trying the move."
    ) in flowed_dispatch
    assert dispatch.index("move only when it reads `shared-service`") < (
        dispatch.index("1. Move once every Sub-agent")
    )
    # Binding stays open in a ``--standalone`` session, with one warning.
    assert (
        "quitting that `--standalone` client stops its server and orphans the Agent Run"
    ) in " ".join(text.split())
    # A move that applied without Dashpot's record leaves the session where
    # Cleanup cannot see it, so it moves back before handing off.
    assert (
        "Move the session back first: steps 2 and 3 with the directory it came from"
    ) in flowed_dispatch
    assert messages == [
        f"OpenCode release on PATH: {ACCEPTED}, the last verified release{ELSEWHERE}",
        f"installed the OpenCode plugin in {plugin_file(home)}",
        f"installed the OpenCode terminal plugin in {terminal_plugin_file(home)}",
        f"hook publisher: {command}",
        f"installed Dashpot Issue work skill in {skill}",
        f"installed Dashpot Issue arc skill in {home / 'skills' / 'dashpot-execute-issues'}",
        f"installed Dashpot worker agent in {home / 'agent' / 'dashpot-worker.md'}",
    ]

    again = install_integration("opencode", home, command_path=command)

    assert again[1] == f"OpenCode plugin already installed in {plugin_file(home)}"
    assert plugin_file(home).read_text() == installed


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_rendered_plugin_is_a_module_node_can_parse(tmp_path: Path) -> None:
    module = tmp_path / "dashpot.mjs"
    module.write_text(
        render_plugin(tmp_path / 'it\'s "here"' / "dashpot-opencode-hook")
    )

    checked = subprocess.run(
        ["node", "--check", str(module)], capture_output=True, text=True, check=False
    )

    assert checked.returncode == 0, checked.stderr


def test_install_rebinds_a_plugin_to_a_moved_helper(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path / "old"))
    moved = helper(tmp_path / "new")

    messages = install_integration("opencode", home, command_path=moved)

    assert messages[1] == f"updated the OpenCode plugin in {plugin_file(home)}"
    assert plugin_file(home).read_text() == render_plugin(moved)


def test_install_refuses_a_plugin_dashpot_does_not_manage(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    plugin_file(home).parent.mkdir()
    plugin_file(home).write_text("export const Mine = async () => ({})\n")

    with pytest.raises(IntegrationError, match="is not a plugin Dashpot manages"):
        install_integration("opencode", home, command_path=helper(tmp_path))

    assert plugin_file(home).read_text() == "export const Mine = async () => ({})\n"
    assert not (home / "skills").exists()


def test_install_refuses_while_the_opencode_on_path_is_v1(
    tmp_path: Path, opencode_on_path: Path
) -> None:
    home = opencode_home(tmp_path)
    # OpenCode v1 printed a bare release.
    reports(opencode_on_path, "1.18.30")

    with pytest.raises(IntegrationError) as refused:
        install_integration("opencode", home, command_path=helper(tmp_path))

    assert str(refused.value) == (
        "the opencode on PATH is OpenCode 1.18.30, and Dashpot observes OpenCode "
        "v2 only; install OpenCode 2.x and retry"
    )
    assert not plugin_file(home).exists()
    assert not (home / "skills").exists()
    assert not (home / "agent").exists()


@pytest.mark.parametrize(
    ("reported", "first"),
    [
        ("opencode v3.0.0", "OpenCode release on PATH: 3.0.0"),
        ("nightly", "OpenCode release on PATH: unreadable"),
    ],
)
def test_install_warns_about_a_release_that_is_not_v2_or_cannot_be_read(
    tmp_path: Path, opencode_on_path: Path, reported: str, first: str
) -> None:
    home = opencode_home(tmp_path)
    reports(opencode_on_path, reported)

    messages = install_integration("opencode", home, command_path=helper(tmp_path))

    assert messages[0] == first
    assert messages[1].startswith("warning: ")
    assert plugin_file(home).is_file()


@pytest.mark.parametrize(
    ("release", "standing"), [("2.99.0", "newer"), ("2.0.23", "older")]
)
def test_install_compares_another_v2_release_and_warns_of_nothing(
    tmp_path: Path, opencode_on_path: Path, release: str, standing: str
) -> None:
    home = opencode_home(tmp_path)
    reports(opencode_on_path, f"opencode v{release}")

    messages = install_integration("opencode", home, command_path=helper(tmp_path))

    assert messages[0] == (
        f"OpenCode release on PATH: {release}, {standing} than the last verified "
        f"release, {ACCEPTED}{ELSEWHERE}"
    )
    assert not any(message.startswith("warning:") for message in messages)
    assert plugin_file(home).is_file()


def test_install_cannot_ask_an_opencode_that_is_not_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = opencode_home(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    messages = install_integration("opencode", home, command_path=helper(tmp_path))

    assert messages[0] == "OpenCode release on PATH: none found"
    assert plugin_file(home).is_file()


def test_install_needs_opencodes_configuration_directory(tmp_path: Path) -> None:
    with pytest.raises(IntegrationError, match="no OpenCode configuration directory"):
        install_integration(
            "opencode", tmp_path / "missing", command_path=helper(tmp_path)
        )


def test_the_integration_is_where_opencode_config_dir_points(
    tmp_path: Path, _home: Path
) -> None:
    default = _home / ".config" / "opencode"
    configured = tmp_path / "work-opencode"
    default.mkdir(parents=True)
    configured.mkdir()
    environment = IntegrationEnvironment(
        environ={"OPENCODE_CONFIG_DIR": str(configured)},
        version_probe=lambda _harness: f"opencode v{ACCEPTED}",
    )
    note = (
        "OPENCODE_CONFIG_DIR is set here; an OpenCode service or terminal started "
        "without the same value does not load what is installed in "
        f"{configured}"
    )

    def files() -> set[Path]:
        return {path for path in configured.rglob("*") if path.is_file()}

    def reported() -> list[str]:
        return integration_status(
            "opencode",
            state_dir=tmp_path / "state",
            current=tmp_path,
            environment=environment,
        )

    installed = install_integration(
        "opencode", command_path=helper(tmp_path), environment=environment
    )

    assert installed.count(note) == 1
    assert {
        plugin_file(configured),
        terminal_plugin_file(configured),
        configured / "agent" / "dashpot-worker.md",
        configured / "skills" / "dashpot-issue-work" / "SKILL.md",
        configured / "skills" / "dashpot-execute-issues" / "SKILL.md",
    } <= files()
    assert list(default.iterdir()) == []
    report = reported()
    assert report[0] == (
        f"OpenCode configuration directory: {configured} (from OPENCODE_CONFIG_DIR)"
    )
    assert f"plugin installed in {plugin_file(configured)}" in report
    assert report.count(note) == 1

    # ``--installed`` finds and repairs it there, and nowhere without the variable.
    terminal_plugin_file(configured).unlink()
    commands: dict[Harness, Path] = {"opencode": helper(tmp_path)}
    refreshed = refresh_integrations(command_paths=commands, environment=environment)
    assert [item.outcome for item in refreshed if item.harness == "opencode"] == [
        "installed"
    ]
    assert terminal_plugin_file(configured).is_file()
    for environ in ({}, {"OPENCODE_CONFIG_DIR": ""}):
        elsewhere = IntegrationEnvironment(environ=environ)
        assert integration_presence("opencode", environment=elsewhere).detail == (
            f"no Dashpot plugin at {plugin_file(default)}"
        )

    remove_integration("opencode", environment=environment)

    assert files() == set()
    assert reported().count(note) == 1
    assert integration_presence("opencode", environment=environment).detail == (
        f"no Dashpot plugin at {plugin_file(configured)} "
        f"(OPENCODE_CONFIG_DIR names {configured})"
    )


@pytest.mark.parametrize("environ", [{}, {"OPENCODE_CONFIG_DIR": ""}])
def test_an_unset_or_empty_opencode_config_dir_leaves_the_default_directory(
    tmp_path: Path, _home: Path, environ: dict[str, str]
) -> None:
    default = _home / ".config" / "opencode"
    default.mkdir(parents=True)
    environment = IntegrationEnvironment(
        environ=environ, version_probe=lambda _harness: f"opencode v{ACCEPTED}"
    )

    messages = install_integration(
        "opencode", command_path=helper(tmp_path), environment=environment
    ) + integration_status(
        "opencode",
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=environment,
    )

    assert plugin_file(default).is_file()
    assert "OPENCODE_CONFIG_DIR" not in "\n".join(messages)


def test_opencode_config_dir_naming_the_default_directory_decides_nothing(
    tmp_path: Path, _home: Path
) -> None:
    default = _home / ".config" / "opencode"
    default.mkdir(parents=True)
    linked = tmp_path / "linked"
    linked.symlink_to(default)
    for named in (default, linked):
        environment = IntegrationEnvironment(
            environ={"OPENCODE_CONFIG_DIR": str(named)},
            version_probe=lambda _harness: f"opencode v{ACCEPTED}",
        )

        messages = install_integration(
            "opencode", command_path=helper(tmp_path), environment=environment
        )

        # A service started without the variable loads this one too.
        assert "OPENCODE_CONFIG_DIR is set here" not in "\n".join(messages)
        assert plugin_file(default).is_file()


@pytest.mark.parametrize("value", ["opencode", "./opencode", "~/opencode"])
def test_a_relative_opencode_config_dir_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # What a relative path names from here, OpenCode need not read.
    named = tmp_path / value
    named.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    environment = IntegrationEnvironment(environ={"OPENCODE_CONFIG_DIR": value})
    refusal = (
        f"OPENCODE_CONFIG_DIR is the relative path {Path(value)}: OpenCode's server "
        "loads no plugin from a relative directory, and each OpenCode process "
        "resolves it from its own working directory; set it to an absolute path, "
        "or unset it, and retry"
    )

    with pytest.raises(IntegrationError) as install_refused:
        install_integration(
            "opencode", command_path=helper(tmp_path), environment=environment
        )
    with pytest.raises(IntegrationError) as remove_refused:
        remove_integration("opencode", environment=environment)
    report = integration_status(
        "opencode",
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=environment,
    )
    refreshed = refresh_integrations(environment=environment)
    combined = integrations_status(
        state_dir=tmp_path / "state", current=tmp_path, environment=environment
    )

    assert str(install_refused.value) == str(remove_refused.value) == refusal
    assert report == [refusal]
    # The other harnesses are refreshed and reported as they would be.
    assert [(item.harness, item.outcome, item.error) for item in refreshed] == [
        ("claude-code", "not integrated", None),
        ("codex", "not integrated", None),
        ("opencode", "refused", refusal),
    ]
    assert [item.messages for item in combined.harnesses] == [(), (), (refusal,)]
    assert list(named.iterdir()) == []


def test_install_refuses_a_helper_inside_a_linked_worktree(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    _main, linked = linked_worktree(tmp_path)

    with pytest.raises(IntegrationError, match=f"linked Worktree {linked}"):
        install_integration(
            "opencode",
            home,
            command_path=environment_publisher(linked, "opencode"),
        )

    assert not plugin_file(home).exists()
    assert not terminal_plugin_file(home).exists()


def test_an_installation_with_only_the_server_plugin_gains_the_terminal_plugin(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    command = helper(tmp_path)
    environment = IntegrationEnvironment(
        environ={}, version_probe=lambda _harness: None
    )
    install_integration("opencode", home, command_path=command)
    spec = integration("opencode")
    assert not has_update(spec, home, environment)
    # As an earlier Dashpot left it.
    shutil.rmtree(terminal_plugin_file(home).parent)

    assert has_update(spec, home, environment)
    assert integration_presence("opencode", home, environment=environment).state == (
        "integrated"
    )
    assert f"terminal plugin not installed: no {terminal_plugin_file(home)}" in (
        status(home, tmp_path)
    )

    messages = install_integration("opencode", home, command_path=command)

    assert messages[1:3] == [
        f"OpenCode plugin already installed in {plugin_file(home)}",
        f"installed the OpenCode terminal plugin in {terminal_plugin_file(home)}",
    ]
    assert terminal_plugin_file(home).read_text() == render_terminal_plugin()
    assert not has_update(spec, home, environment)


def test_an_older_terminal_plugin_is_reported_and_updated(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    command = helper(tmp_path)
    environment = IntegrationEnvironment(
        environ={}, version_probe=lambda _harness: None
    )
    install_integration("opencode", home, command_path=command)
    path = terminal_plugin_file(home)
    path.write_text(path.read_text().replace("LOOK_MS = 250", "LOOK_MS = 500"))

    assert has_update(integration("opencode"), home, environment)
    assert (
        f"terminal plugin update available at {path}; run 'dashpot integrate "
        "opencode' to repair"
    ) in status(home, tmp_path)

    messages = install_integration("opencode", home, command_path=command)

    assert f"updated the OpenCode terminal plugin in {path}" in messages
    assert path.read_text() == render_terminal_plugin()


@pytest.mark.parametrize("held_by", ["file", "directory", "dangling link"])
def test_whatever_else_is_at_the_terminal_plugins_path_is_left_alone(
    tmp_path: Path, held_by: str
) -> None:
    home = opencode_home(tmp_path)
    path = terminal_plugin_file(home)
    path.parent.mkdir(parents=True)
    if held_by == "file":
        path.write_text('export default { id: "mine", setup() {} }\n')
    elif held_by == "directory":
        path.mkdir()
    else:
        path.symlink_to(tmp_path / "nowhere")

    # Nothing is written, the server's plugin included.
    with pytest.raises(IntegrationError, match=f"{path}.*move it and retry"):
        install_integration("opencode", home, command_path=helper(tmp_path))
    assert not plugin_file(home).exists()
    assert not (home / "skills").exists()

    messages = status(home, tmp_path)
    assert messages[0] == f"not installed: no {plugin_file(home)}"
    assert messages[1].startswith("terminal plugin conflict: ")
    environment = IntegrationEnvironment(
        skills=(), agents=(), environ={}, version_probe=lambda _harness: None
    )
    presence = integration_presence("opencode", home, environment=environment)
    assert presence.state == "not integrated"

    # An installation it kept from the terminal plugin has no update to make.
    plugin_file(home).write_text(render_plugin(helper(tmp_path)))
    assert not has_update(integration("opencode"), home, environment)
    messages = remove_integration("opencode", home)
    assert messages[0] == f"removed the OpenCode plugin {plugin_file(home)}"
    assert messages[1].startswith(f"left {path} unchanged: ")
    assert os.path.lexists(path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_a_terminal_plugin_that_cannot_be_written_leaves_the_rest_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = opencode_home(tmp_path)
    command = helper(tmp_path)
    path = terminal_plugin_file(home)
    path.parent.mkdir(parents=True)
    # Refused before anything is written, while that can be told beforehand.
    path.parent.chmod(0o555)
    try:
        with pytest.raises(IntegrationError, match=f"{path.parent} is not writable"):
            install_integration("opencode", home, command_path=command)
        assert not plugin_file(home).exists()
        # A write that fails past the checks does not stop the others.
        monkeypatch.setattr(
            "dashpot.sessions.integrate.writes._unwritable", lambda _directory: None
        )
        with pytest.raises(IncompleteIntegrationError) as incomplete:
            install_integration("opencode", home, command_path=command)
    finally:
        path.parent.chmod(0o755)
    assert str(incomplete.value).startswith(
        f"could not install the OpenCode terminal plugin in {path}: [Errno 13] "
    )
    assert plugin_file(home).read_text() == render_plugin(command)
    assert (home / "agent" / "dashpot-worker.md").is_file()

    install_integration("opencode", home, command_path=command)

    assert path.read_text() == render_terminal_plugin()


def test_remove_keeps_what_else_is_in_the_terminal_plugins_directory(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    notes = terminal_plugin_file(home).with_name("notes.md")
    notes.write_text("mine\n")

    remove_integration("opencode", home)

    assert not terminal_plugin_file(home).exists()
    assert notes.read_text() == "mine\n"


def test_a_terminal_plugin_left_without_the_servers_is_a_partial_integration(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    plugin_file(home).unlink()
    environment = IntegrationEnvironment(
        skills=(), agents=(), environ={}, version_probe=lambda _harness: None
    )

    presence = integration_presence("opencode", home, environment=environment)

    assert presence.state == "partial"
    assert presence.detail == (
        f"no Dashpot plugin at {plugin_file(home)}, but the OpenCode terminal "
        f"plugin at {terminal_plugin_file(home)}"
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_remove_carries_on_past_a_terminal_plugin_it_cannot_unlink(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    path = terminal_plugin_file(home)
    path.parent.chmod(0o555)
    try:
        with pytest.raises(IncompleteRemovalError) as incomplete:
            remove_integration("opencode", home)
    finally:
        path.parent.chmod(0o755)

    assert str(incomplete.value).startswith(
        f"could not remove the OpenCode terminal plugin {path}: [Errno 13] "
    )
    assert not plugin_file(home).exists()
    assert not (home / "agent" / "dashpot-worker.md").exists()


def test_remove_takes_only_what_opencodes_integration_owns(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    claude_skill = _home / ".claude" / "skills" / "dashpot-issue-work"
    claude_skill.mkdir(parents=True)
    (claude_skill / "SKILL.md").write_text(f"{ISSUE_WORK_SKILL.marker}\n")

    messages = remove_integration("opencode", home)

    skill = home / "skills" / "dashpot-issue-work"
    assert messages == [
        f"removed the OpenCode plugin {plugin_file(home)}",
        f"removed the OpenCode terminal plugin {terminal_plugin_file(home)}",
        f"removed the Dashpot Issue work skill from {skill}",
        f"removed the Dashpot Issue arc skill from {home / 'skills' / 'dashpot-execute-issues'}",
        f"removed the Dashpot worker agent from {home / 'agent' / 'dashpot-worker.md'}",
    ]
    assert not plugin_file(home).exists()
    assert not skill.exists()
    assert (claude_skill / "SKILL.md").is_file()
    # OpenCode reads every directory beside the plugin as one more plugin.
    assert not terminal_plugin_file(home).parent.exists()
    assert remove_integration("opencode", home)[:2] == [
        f"OpenCode plugin is not installed: no {plugin_file(home)}",
        f"OpenCode terminal plugin is not installed: no {terminal_plugin_file(home)}",
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_remove_carries_on_past_a_plugin_it_cannot_unlink(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    plugin_file(home).parent.chmod(0o555)
    try:
        with pytest.raises(IncompleteRemovalError) as incomplete:
            remove_integration("opencode", home)
    finally:
        plugin_file(home).parent.chmod(0o755)

    assert str(incomplete.value).startswith(
        f"could not remove the OpenCode plugin {plugin_file(home)}: [Errno 13] "
    )
    skill = skill_directory(integration("opencode"), home, ISSUE_WORK_SKILL, {})
    assert f"removed the Dashpot Issue work skill from {skill}" in (
        incomplete.value.messages
    )
    assert plugin_file(home).is_file()


def test_remove_leaves_a_plugin_dashpot_does_not_manage(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    plugin_file(home).parent.mkdir()
    plugin_file(home).write_text("export const Mine = async () => ({})\n")

    messages = remove_integration("opencode", home)

    assert messages[0].startswith(f"left {plugin_file(home)} unchanged: ")
    assert plugin_file(home).is_file()


def test_status_of_a_current_installation(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    command = helper(tmp_path)
    install_integration("opencode", home, command_path=command)

    messages = status(home, tmp_path)

    assert messages[:4] == [
        f"plugin installed in {plugin_file(home)}",
        f"hook publisher: {command}",
        f"terminal plugin installed in {terminal_plugin_file(home)}",
        f"Issue work skill installed in {home / 'skills' / 'dashpot-issue-work'} "
        f"for Dashpot {BUNDLED_SKILL_VERSION}",
    ]
    assert (
        f"OpenCode release on PATH: {ACCEPTED}, the last verified release{ELSEWHERE}"
        in messages
    )
    service = tmp_path / "home" / ".local" / "state" / "opencode" / "service.json"
    assert f"OpenCode service: none registered in {service}" in messages
    assert not any(message.startswith("warning:") for message in messages)
    assert messages[-1] == (
        "Agent Session identity claimed here: none for OpenCode (only a shell "
        "OpenCode ran for its agent, prepared by the plugin, carries one)"
    )


def test_status_reports_what_needs_repair(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    assert f"not installed: no {plugin_file(home)}" in status(home, tmp_path)
    command = helper(tmp_path)
    install_integration("opencode", home, command_path=command)
    stale = plugin_file(home).read_text().replace("QUEUE_LIMIT = 16", "QUEUE_LIMIT = 4")
    plugin_file(home).write_text(stale)
    command.chmod(0o644)

    messages = status(home, tmp_path)

    assert f"plugin update available at {plugin_file(home)}; run 'dashpot " in (
        "\n".join(messages)
    )
    assert f"hook publisher at {command} is not executable" in messages

    command.unlink()
    assert any(
        message.startswith(f"hook publisher missing at {command}")
        for message in status(home, tmp_path)
    )

    for unbound in ("", 'const HELPER = "\\q";\n'):
        plugin_file(home).write_text(f"// dashpot-managed-plugin: opencode\n{unbound}")
        assert status(home, tmp_path)[0].startswith(
            f"plugin at {plugin_file(home)} names no hook publisher"
        )


def test_status_names_a_conflicting_plugin(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    plugin_file(home).mkdir(parents=True)

    messages = status(home, tmp_path)

    assert messages[0].startswith(
        f"plugin conflict: cannot read the plugin at {plugin_file(home)}"
    )


def test_status_warns_about_a_linked_worktree_helper(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    main, linked = linked_worktree(tmp_path)
    install_integration(
        "opencode", home, command_path=environment_publisher(main, "opencode")
    )
    linked_helper = environment_publisher(linked, "opencode")
    plugin_file(home).write_text(render_plugin(linked_helper))

    messages = status(home, tmp_path)

    assert any(
        message.startswith(
            f"warning: that publisher lives in the linked Worktree {linked}"
        )
        for message in messages
    )


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        (None, ["OpenCode release on PATH: none found"]),
        (
            f"opencode v{ACCEPTED}",
            [
                f"OpenCode release on PATH: {ACCEPTED}, the last verified release{ELSEWHERE}"
            ],
        ),
        (
            f"OpenCode V{ACCEPTED}\n",
            [
                f"OpenCode release on PATH: {ACCEPTED}, the last verified release{ELSEWHERE}"
            ],
        ),
        (
            "opencode v2.99.0",
            [
                "OpenCode release on PATH: 2.99.0, newer than the last verified "
                f"release, {ACCEPTED}{ELSEWHERE}",
            ],
        ),
        (
            "opencode v2.0.23",
            [
                "OpenCode release on PATH: 2.0.23, older than the last verified "
                f"release, {ACCEPTED}{ELSEWHERE}",
            ],
        ),
        (
            "opencode v2.0.0-next.3",
            [
                "OpenCode release on PATH: 2.0.0-next.3, older than the last "
                f"verified release, {ACCEPTED}{ELSEWHERE}",
            ],
        ),
        (
            "1.18.30",
            [
                "OpenCode release on PATH: 1.18.30, refused",
                "warning: Dashpot observes OpenCode v2 only: under 1.18.30 the "
                "plugin publishes nothing and no command can opt in; install "
                "OpenCode 2.x and run 'dashpot integrate opencode'",
            ],
        ),
        (
            "opencode v3.0.0",
            [
                "OpenCode release on PATH: 3.0.0",
                "warning: OpenCode 3.0.0 is not v2, so the plugin observes nothing "
                "under it; install OpenCode 2.x",
            ],
        ),
        (
            "opencode nightly",
            [
                "OpenCode release on PATH: unreadable",
                "warning: Dashpot cannot read an OpenCode release in 'opencode "
                "nightly', so cannot tell whether the plugin observes it",
            ],
        ),
        # A form no harness publishes, which could not be put in order.
        (
            "opencode v2.99.0+build",
            [
                "OpenCode release on PATH: unreadable",
                "warning: Dashpot cannot read an OpenCode release in 'opencode "
                "v2.99.0+build', so cannot tell whether the plugin observes it",
            ],
        ),
    ],
)
def test_status_names_the_release_on_path(
    tmp_path: Path, version: str | None, expected: list[str]
) -> None:
    home = opencode_home(tmp_path)

    messages = status(home, tmp_path, version_probe=lambda _harness: version)

    start = messages.index(expected[0])
    assert messages[start : start + len(expected)] == expected
    # Only a release that is warned about gets a second line.
    assert [message for message in messages if message.startswith("warning:")] == (
        expected[1:]
    )


SERVICE = ProcessIdentity(
    4100, 1, "/opt/opencode/bin/opencode", "Sat Oct  3 02:00:00 2026"
)


def registered(state: Path, document: str) -> Path:
    path = state / "opencode" / "service.json"
    path.parent.mkdir(parents=True)
    path.write_text(document)
    return path


@pytest.mark.parametrize(
    ("observed", "running"),
    [
        (ProcessPresent(SERVICE), ""),
        # As OpenCode Desktop's bundled executable starts it.
        (ProcessPresent(replace(SERVICE, command="opencode-cli")), ""),
        (
            ProcessUnobservable(SERVICE.pid, "ps-timeout"),
            ", could not be observed (ps-timeout)",
        ),
    ],
)
@pytest.mark.parametrize(
    ("release", "reported"),
    [
        (ACCEPTED, [f"{ACCEPTED}, the last verified release"]),
        ("2.0.21", [f"2.0.21, older than the last verified release, {ACCEPTED}"]),
        ("2.99.0", [f"2.99.0, newer than the last verified release, {ACCEPTED}"]),
        (
            "3.0.0",
            [
                "3.0.0",
                "warning: OpenCode 3.0.0 is not v2, so the plugin observes nothing "
                "under it; install OpenCode 2.x",
            ],
        ),
    ],
)
def test_status_names_the_running_services_release(
    tmp_path: Path,
    observed: ProcessObservation,
    running: str,
    release: str,
    reported: list[str],
) -> None:
    home = opencode_home(tmp_path)
    state = tmp_path / "xdg-state"
    # The registration also carries the service's id, URL and password.
    path = registered(
        state,
        json.dumps(
            {
                "id": "a",
                "version": release,
                "url": "http://127.0.0.1:4096",
                "pid": SERVICE.pid,
                "password": "secret",
            }
        ),
    )

    messages = status(
        home,
        tmp_path,
        environ={"XDG_STATE_HOME": str(state)},
        lookup=lambda pid: observed if pid == SERVICE.pid else ProcessAbsent(pid),
    )

    start = messages.index(
        f"OpenCode service: pid {SERVICE.pid}, registered in {path}{running}"
    )
    # A client of another release replaces the service, so the service can
    # run a release the PATH does not.
    first, *warnings = reported
    assert messages[start + 1 : start + 1 + len(reported)] == [
        f"OpenCode service release: {first}",
        *warnings,
    ]
    assert [message for message in messages if message.startswith("warning:")] == (
        warnings
    )
    assert not any("secret" in message for message in messages)


def test_status_reads_a_killed_services_registration_as_no_service(
    tmp_path: Path,
) -> None:
    home = opencode_home(tmp_path)
    state = tmp_path / "xdg-state"
    path = registered(state, json.dumps({"version": ACCEPTED, "pid": SERVICE.pid}))

    messages = status(home, tmp_path, environ={"XDG_STATE_HOME": str(state)})

    assert (
        f"OpenCode service: none running; {path} names pid {SERVICE.pid}, which "
        "has exited"
    ) in messages
    assert not any(
        message.startswith("OpenCode service release") for message in messages
    )


@pytest.mark.parametrize(
    ("document", "why"),
    [
        ("{", "Invalid JSON"),
        (json.dumps({"version": ACCEPTED}), "pid"),
        (json.dumps({"version": ACCEPTED, "pid": 0}), "pid"),
    ],
)
def test_status_names_a_registration_it_cannot_read(
    tmp_path: Path, document: str, why: str
) -> None:
    home = opencode_home(tmp_path)
    state = tmp_path / "xdg-state"
    path = registered(state, document)

    messages = status(home, tmp_path, environ={"XDG_STATE_HOME": str(state)})

    unread = [
        m for m in messages if m.startswith(f"OpenCode service: cannot read {path}: ")
    ]
    assert len(unread) == 1
    assert why in unread[0]


def test_status_reads_a_reused_pid_as_no_service(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)
    state = tmp_path / "xdg-state"
    path = registered(state, json.dumps({"version": ACCEPTED, "pid": SERVICE.pid}))
    # After a reboot, another process can hold a killed service's pid.
    other = ProcessIdentity(SERVICE.pid, 1, "/usr/bin/sleep", SERVICE.started_at)

    messages = status(
        home,
        tmp_path,
        environ={"XDG_STATE_HOME": str(state)},
        lookup=lambda pid: (
            ProcessPresent(other) if pid == SERVICE.pid else ProcessAbsent(pid)
        ),
    )

    assert (
        f"OpenCode service: none running; {path} names pid {SERVICE.pid}, which "
        "is now another process"
    ) in messages
    assert not any(
        message.startswith("OpenCode service release") for message in messages
    )


def test_status_cannot_place_the_registration_under_a_relative_state_directory(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    registered(_home / ".local" / "state", json.dumps({"version": ACCEPTED, "pid": 1}))

    messages = status(home, tmp_path, environ={"XDG_STATE_HOME": "relative"})

    assert (
        "OpenCode service: unknown; XDG_STATE_HOME is relative, so where OpenCode "
        "registers its service depends on the process that wrote it"
    ) in messages


def test_status_finds_the_registration_under_the_default_state_directory(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    # An empty XDG_STATE_HOME is unset, to OpenCode as to Dashpot.
    path = _home / ".local" / "state" / "opencode" / "service.json"
    path.mkdir(parents=True)

    messages = status(home, tmp_path, environ={"XDG_STATE_HOME": ""})

    assert any(
        m.startswith(f"OpenCode service: cannot read {path}: ") for m in messages
    )


def test_status_names_the_refusal_a_v1_shell_carries(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)

    messages = status(
        home, tmp_path, environ={"DASHPOT_OPENCODE_REFUSAL": "opencode-v1"}
    )

    assert messages[-1].startswith(
        "Agent Session identity claimed here: none for OpenCode (this command "
        "runs in OpenCode v1, and Dashpot observes OpenCode v2 only"
    )


def test_status_asks_the_opencode_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = opencode_home(tmp_path)
    binary = tmp_path / "path" / "opencode"
    binary.parent.mkdir()
    reports(binary, "opencode v2.0.21")
    monkeypatch.setenv("PATH", str(binary.parent))

    messages = integration_status(
        "opencode",
        home,
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=IntegrationEnvironment(environ={}),
    )

    assert (
        "OpenCode release on PATH: 2.0.21, older than the last verified release, "
        f"{ACCEPTED}{ELSEWHERE}"
    ) in messages
    for broken, reason in (
        ("#!/bin/sh\nexit 3\n", "'opencode --version' exited with status 3"),
        ("#!/nonexistent/interpreter\n", f"command not found: {binary}"),
    ):
        binary.write_text(broken)
        messages = integration_status(
            "opencode",
            home,
            state_dir=tmp_path / "state",
            current=tmp_path,
            environment=IntegrationEnvironment(environ={}),
        )
        start = messages.index(f"OpenCode release on PATH: unreadable: {reason}")
        assert messages[start + 1] == (
            "warning: Dashpot cannot read that OpenCode's release, so cannot tell "
            "whether the plugin observes it"
        )
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    messages = integration_status(
        "opencode",
        home,
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=IntegrationEnvironment(environ={}),
    )
    assert "OpenCode release on PATH: none found" in messages


def test_status_warns_when_opencode_runs_without_plugins(tmp_path: Path) -> None:
    home = opencode_home(tmp_path)

    messages = status(home, tmp_path, environ={"OPENCODE_PURE": "1"})

    assert any(
        message.startswith("warning: OPENCODE_PURE is set") for message in messages
    )


def test_status_warns_about_another_harness_copy_opencode_also_discovers(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    (_home / ".codex").mkdir()
    install_integration(
        "codex", _home / ".codex", command_path=helper(tmp_path / "codex")
    )
    agents_skill = _home / ".agents" / "skills" / "dashpot-issue-work"
    claude_skill = _home / ".claude" / "skills" / "dashpot-issue-work"
    claude_skill.mkdir(parents=True)
    (claude_skill / "SKILL.md").write_bytes(b"\xff not a skill Dashpot wrote\n")

    messages = status(home, tmp_path)

    warnings = [message for message in messages if "also discovers" in message]
    assert warnings == [
        f"warning: OpenCode also discovers the Issue work skill at {claude_skill}, "
        "which differs from this Dashpot's, and may use either; run 'dashpot "
        "integrate claude-code' or move it"
    ]
    assert (agents_skill / "SKILL.md").is_file()


def test_status_checks_the_claude_code_skills_opencode_reads_from_the_home_directory(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    configured = tmp_path / "work-claude"
    # OpenCode reads Claude Code's skills from ``~/.claude`` alone, so a copy
    # where ``CLAUDE_CONFIG_DIR`` points is not one it discovers.
    for skills in (_home / ".claude" / "skills", configured / "skills"):
        stale = skills / "dashpot-issue-work"
        stale.mkdir(parents=True)
        (stale / "SKILL.md").write_bytes(b"\xff not a skill Dashpot wrote\n")

    messages = status(home, tmp_path, environ={"CLAUDE_CONFIG_DIR": str(configured)})

    discovered = _home / ".claude" / "skills" / "dashpot-issue-work"
    assert [message for message in messages if "also discovers" in message] == [
        f"warning: OpenCode also discovers the Issue work skill at {discovered}, "
        "which differs from this Dashpot's, and may use either; move it"
    ]


def test_status_warns_about_another_copy_of_the_plugin_opencode_also_loads(
    tmp_path: Path, _home: Path
) -> None:
    home = opencode_home(tmp_path)
    install_integration("opencode", home, command_path=helper(tmp_path))
    worktree = _home / "project"
    (worktree / ".git").mkdir(parents=True)
    current = worktree / "src"
    configured = tmp_path / "custom"
    configured.mkdir()
    # OpenCode loads every plugin file of each directory, whatever its name.
    # It looks for a project's from the working directory to the filesystem
    # root, so one above the Worktree counts too.
    copies = [
        home / "plugin" / "dashpot-old.ts",
        worktree / ".opencode" / "plugins" / "dashpot.js",
        _home / ".opencode" / "plugins" / "other.js",
        tmp_path / ".opencode" / "plugins" / "dashpot.js",
    ]
    # A user's own plugin of the same name is no copy of Dashpot's.
    for copy in copies:
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(plugin_file(home), copy)
    plugin_file(current / ".opencode").parent.mkdir(parents=True)
    plugin_file(current / ".opencode").write_text("export default {}\n")

    def warned(environ: Mapping[str, str], directory: Path = home) -> list[str]:
        messages = integration_status(
            "opencode",
            directory,
            state_dir=tmp_path / "state",
            current=current,
            environment=IntegrationEnvironment(
                environ=environ, version_probe=lambda _harness: f"opencode v{ACCEPTED}"
            ),
        )
        prefix = "warning: OpenCode also loads a copy of the Dashpot plugin at "
        return [
            message.removeprefix(prefix).split(";")[0]
            for message in messages
            if message.startswith(prefix)
        ]

    assert warned({}) == [str(copy) for copy in copies]
    # Without project configuration, OpenCode looks in no directory above, the
    # home directory among them.
    assert warned({"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}) == [str(copies[0])]
    # The variable replaces the default directory, whose copies are then not
    # loaded. The one it names is read once, though it is a project's too.
    environ = {"OPENCODE_CONFIG_DIR": str(configured)}
    install_integration("opencode", configured, command_path=helper(tmp_path))
    assert warned(environ, configured) == [str(copy) for copy in copies[1:]]
    named = worktree / ".opencode"
    second = named / "plugin" / "second.js"
    second.parent.mkdir()
    shutil.copy(plugin_file(home), second)
    assert warned({"OPENCODE_CONFIG_DIR": str(named)}, named) == [
        str(copy) for copy in (second, *copies[2:])
    ]

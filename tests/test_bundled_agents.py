"""``dashpot integrate``: every bundled agent definition, installed, checked and removed.

OpenCode's integration manages one file per agent definition Dashpot
bundles, beside its plugin and skills, and only a file that carries that
agent's own marker (ADR 0093). Codex and Claude Code install none. A second
bundled agent is injected from a fixture file, so behaviour across several
agents is exercised while Dashpot ships one.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from dashpot.core.harness_names import Harness
from dashpot.sessions.integrate import (
    BUNDLED_AGENTS,
    BUNDLED_AGENTS_ROOT,
    BUNDLED_SKILL_VERSION,
    ISSUE_WORK_SKILL,
    WORKER_AGENT,
    BundledAgent,
    IncompleteRemovalError,
    IntegrationEnvironment,
    IntegrationError,
    agent_file,
    configuration_directory,
    install_integration,
    integration,
    integration_presence,
    integration_status,
    remove_integration,
    skill_directory,
)
from dashpot.sessions.integrate.harness import has_update
from helpers import accepted_version

# The keys OpenCode 2.0.22 decodes as a native agent definition
# (packages/schema/src/config/agent.ts, plus ``variant``). Any other
# frontmatter key makes it decode the whole file as a v1 definition.
NATIVE_AGENT_KEYS = {
    "model",
    "variant",
    "request",
    "system",
    "description",
    "mode",
    "hidden",
    "color",
    "steps",
    "disabled",
    "permissions",
}


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every harness's user directories inside the test's own directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    return home


@pytest.fixture
def second(tmp_path: Path) -> BundledAgent:
    """A second bundled agent definition."""
    source = tmp_path / "bundled" / "fixture-second-agent.md"
    source.parent.mkdir(parents=True)
    agent = BundledAgent(
        name="fixture-second-agent", label="second agent", source=source
    )
    source.write_text(f"---\n{agent.marker}\ndescription: The second agent.\n---\n")
    return agent


def default_home(harness: Harness) -> Path:
    """The harness's configuration directory in this process's environment."""
    return configuration_directory(integration(harness), os.environ).path


def opencode_home() -> Path:
    """OpenCode's global configuration directory, created as its first run would."""
    default_home("opencode").mkdir(parents=True, exist_ok=True)
    return default_home("opencode")


def publisher(tmp_path: Path, harness: Harness) -> Path:
    command = tmp_path / "bin" / integration(harness).command_name
    command.parent.mkdir(parents=True, exist_ok=True)
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    return command


def install(
    tmp_path: Path, agents: tuple[BundledAgent, ...] = BUNDLED_AGENTS
) -> list[str]:
    return install_integration(
        "opencode",
        opencode_home(),
        command_path=publisher(tmp_path, "opencode"),
        environment=IntegrationEnvironment(
            agents=agents, version_probe=accepted_version
        ),
    )


def status(
    tmp_path: Path, agents: tuple[BundledAgent, ...] = BUNDLED_AGENTS
) -> list[str]:
    return integration_status(
        "opencode",
        opencode_home(),
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=IntegrationEnvironment(
            agents=agents, version_probe=accepted_version, environ={}
        ),
    )


def remove(agents: tuple[BundledAgent, ...] = BUNDLED_AGENTS) -> list[str]:
    return remove_integration(
        "opencode", opencode_home(), environment=IntegrationEnvironment(agents=agents)
    )


def copy_of(agent: BundledAgent) -> Path:
    copy = agent_file(integration("opencode"), opencode_home(), agent)
    assert copy is not None
    return copy


def frontmatter(text: str) -> tuple[list[str], str]:
    """The frontmatter's lines and the body after it."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match is not None
    return str(match.group(1)).splitlines(), text[match.end() :]


def test_the_worker_agent_is_installed_in_opencodes_agent_directory(
    home: Path, tmp_path: Path
) -> None:
    copy = home / ".config" / "opencode" / "agent" / "dashpot-worker.md"
    assert copy_of(WORKER_AGENT) == copy

    messages = install(tmp_path)

    assert f"installed Dashpot worker agent in {copy}" in messages
    assert copy.read_bytes() == WORKER_AGENT.source.read_bytes()
    assert (
        f"worker agent installed in {copy} for Dashpot {BUNDLED_SKILL_VERSION}"
        in status(tmp_path)
    )

    again = install(tmp_path)

    assert f"Dashpot worker agent already installed in {copy}" in again
    assert copy.read_bytes() == WORKER_AGENT.source.read_bytes()


def test_the_worker_agent_denies_the_session_move_to_itself_and_its_sub_agents() -> (
    None
):
    # The skill launches every OpenCode worker by this name.
    assert WORKER_AGENT.name == "dashpot-worker"
    lines, body = frontmatter(WORKER_AGENT.source.read_text(encoding="utf-8"))

    # The marker is a YAML comment inside the frontmatter, which OpenCode's
    # parser skips: neither a key it does not know nor a line in the body,
    # which would become the agent's system prompt.
    assert lines[0] == WORKER_AGENT.marker
    assert all(line.startswith("#") for line in lines if "dashpot-managed" in line)
    keys = {
        line.split(":", 1)[0]
        for line in lines
        if line and not line.startswith(("#", " "))
    }
    assert keys == {"description", "mode", "permissions"}
    assert keys <= NATIVE_AGENT_KEYS
    assert "mode: subagent" in lines
    rules = [line.strip() for line in lines if line.startswith(" ")]
    assert rules == [
        '- action: "*session_move"',
        'resource: "*"',
        "effect: deny",
        # A session it created would run under an agent that has the move tool.
        '- action: "*session_create"',
        'resource: "*"',
        "effect: deny",
        # The same reach through a script's requests to OpenCode's own API
        # (ADR 0247).
        "- action: opencode_api",
        'resource: "*"',
        "effect: deny",
        # OpenCode applies the last rule that matches: a worker launches only
        # another dashpot-worker, which carries the same deny (ADR 0186).
        "- action: subagent",
        'resource: "*"',
        "effect: deny",
        "- action: subagent",
        "resource: dashpot-worker",
        "effect: allow",
        # A worker's question would wait for a person (ADR 0241).
        "- action: question",
        'resource: "*"',
        "effect: deny",
    ]
    # No body, so OpenCode's default system prompt applies; no model is set,
    # so the user's own does.
    assert body == ""
    description = next(line for line in lines if line.startswith("description:"))
    assert "dashpot-execute-issues" in description
    assert "cannot move any session" in description
    # A colon-free description stays a plain YAML scalar.
    assert ":" not in description.removeprefix("description:")


DEFINITION = "warning: another definition of dashpot-worker is in "
LIFTS = (
    "OpenCode reads it after Dashpot's and merges them, so its permission rules "
    "may lift Dashpot's denies; rename or remove it"
)
HOLDS = (
    "OpenCode reads it before Dashpot's and merges them, so Dashpot's denies "
    "still hold, but whatever else it sets applies too; rename or remove it"
)
TURNS_OFF = (
    "OpenCode reads it after Dashpot's, and it turns the agent off; rename or remove it"
)


def written(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def definitions(
    current: Path,
    environ: Mapping[str, str] | None = None,
    configured: Path | None = None,
) -> dict[Path, str]:
    """What ``--status`` run in ``current`` says of each other definition."""
    messages = integration_status(
        "opencode",
        configured or opencode_home(),
        state_dir=current / "state",
        current=current,
        environment=IntegrationEnvironment(
            version_probe=accepted_version, environ=environ or {}
        ),
    )
    found = [
        message.removeprefix(DEFINITION).split("; ", 1)
        for message in messages
        if message.startswith(DEFINITION)
    ]
    reported = {Path(path): effect for path, effect in found}
    # Each is reported once.
    assert len(reported) == len(found)
    return reported


def unreadable(current: Path) -> list[str]:
    return [message for message in status(current) if "could not read" in message]


def test_status_reports_every_other_definition_in_the_global_directory(
    tmp_path: Path,
) -> None:
    install(tmp_path)
    assert definitions(tmp_path) == {}
    home = opencode_home()
    body = "---\nmode: subagent\n---\n"
    named = "---\nname: dashpot-worker\n---\n"
    # OpenCode reads the configuration files, then agent/ and agents/ by
    # path, then mode/ and modes/, and the last rule that matches decides.
    before = [
        written(home / "opencode.json", '{"agents": {"dashpot-worker": {}}}'),
        written(home / "agent" / "another.md", named),
    ]
    after = [
        written(home / "agent" / "team" / "mine.md", named),
        written(home / "agents" / "dashpot-worker.md", body),
        written(home / "mode" / "dashpot-worker.md", body),
        written(home / "modes" / "dashpot-worker.md", body),
    ]
    # None of these is an agent OpenCode knows as dashpot-worker.
    written(home / "agents" / "team" / "dashpot-worker.md", body)
    written(home / "agents" / "node_modules" / "mine.md", named)
    written(home / "modes" / "team" / "mine.md", named)
    written(home / "agents" / "dashpot-worker.txt", body)
    written(home / "agents" / "reviewer.md", body)
    contents = {path: path.read_bytes() for path in home.rglob("*") if path.is_file()}

    assert definitions(tmp_path) == dict.fromkeys(before, HOLDS) | dict.fromkeys(
        after, LIFTS
    )

    # A report only: neither a refresh nor a removal touches any of them.
    install(tmp_path)
    assert {path: path.read_bytes() for path in contents} == contents
    remove()
    assert all(path.read_bytes() == contents[path] for path in (*before, *after))


def test_status_reports_the_definitions_of_the_project_it_runs_in(
    home: Path, tmp_path: Path
) -> None:
    install(tmp_path)
    worktree = home / "project"
    (worktree / ".git").mkdir(parents=True)
    current = worktree / "src"
    current.mkdir()
    configured = tmp_path / "custom"
    defined = '{"agents": {"dashpot-worker": {"mode": "subagent"}}}'
    project = [
        written(current / "opencode.json", defined),
        written(worktree / ".opencode" / "opencode.jsonc", defined),
        written(worktree / ".opencode" / "agent" / "dashpot-worker.md", "Mine.\n"),
        # OpenCode goes on past the Worktree, to the filesystem root.
        written(home / ".opencode" / "agent" / "dashpot-worker.md", "Mine.\n"),
    ]
    above = written(tmp_path / ".opencode" / "agents" / "dashpot-worker.md", "Mine.\n")
    written(configured / "opencode.json", defined)
    written(tmp_path / "elsewhere" / "opencode.json", defined)

    assert definitions(current) == dict.fromkeys([*project, above], LIFTS)
    # OpenCode has no fixed place for ~/.opencode: it reads one only on the way
    # up from the working directory.
    outside = tmp_path / "outside"
    outside.mkdir()
    assert definitions(outside) == {above: LIFTS}
    # The newer variable wins whenever it is set.
    old, new = "OPENCODE_DISABLE_PROJECT_CONFIG", "OPENCODE_CONFIG_PROJECT_DISABLE"
    assert definitions(current, {old: "1"}) == {}
    assert definitions(current, {new: "true"}) == {}
    assert definitions(current, {old: "1", new: "0"}) == definitions(current)


def test_status_reports_the_definitions_beside_a_copy_where_the_variable_points(
    home: Path, tmp_path: Path
) -> None:
    project = home / "project"
    # A global directory of a project's own name is still the global one: what
    # is beside it is read only for a session at or below there.
    configured = project / ".opencode"
    configured.mkdir(parents=True)
    environ = {"OPENCODE_CONFIG_DIR": str(configured)}
    install_integration(
        "opencode",
        command_path=publisher(tmp_path, "opencode"),
        environment=IntegrationEnvironment(
            version_probe=accepted_version, environ=environ
        ),
    )
    defined = '{"agents": {"dashpot-worker": {"mode": "subagent"}}}'
    inside = written(configured / "opencode.json", defined)
    beside = written(project / "opencode.json", defined)
    # OpenCode reads that directory in place of its default one.
    written(opencode_home() / "opencode.json", defined)
    outside = tmp_path / "outside"
    outside.mkdir()

    assert (configured / "agent" / "dashpot-worker.md").is_file()
    assert definitions(outside, environ, configured) == {inside: HOLDS}
    assert definitions(project, environ, configured) == {inside: HOLDS, beside: LIFTS}


def test_a_definition_without_dashpots_beside_it_is_said_to_lack_the_denies(
    tmp_path: Path,
) -> None:
    alone = "Dashpot's own is not installed, so its denies do not apply; rename or remove it"
    mine = written(
        opencode_home() / "opencode.json", '{"agents": {"dashpot-worker": {}}}'
    )
    assert definitions(tmp_path) == {mine: alone}

    # Nor is an agent of the user's own at Dashpot's path Dashpot's.
    written(copy_of(WORKER_AGENT), "Mine.\n")
    assert definitions(tmp_path) == {mine: alone}


def test_a_definition_that_turns_the_agent_off_is_reported_as_such(
    tmp_path: Path,
) -> None:
    install(tmp_path)
    home = opencode_home()
    off = [
        written(
            tmp_path / "opencode.json",
            '{"agents": {"dashpot-worker": {"disabled": true}}}',
        ),
        written(
            home / "agents" / "dashpot-worker.md", "---\ndisabled: true  # mine\n---\n"
        ),
        # OpenCode still reads v1's names.
        written(
            tmp_path / ".opencode" / "opencode.json",
            '{"agent": {"dashpot-worker": {"disable": true}}}',
        ),
        written(home / "mode" / "dashpot-worker.md", "---\ndisable: true\n---\n"),
        written(
            home / "mode" / "mine.md",
            '---\nname: dashpot-worker\n"disabled": true\n---\n',
        ),
    ]
    # Read before Dashpot's, which defines the agent again.
    earlier = written(
        home / "opencode.json", '{"mode": {"dashpot-worker": {"disable": true}}}'
    )
    on = [
        written(home / "modes" / "dashpot-worker.md", "---\ndisabled: false\n---\n"),
        # Beside a key only v2 has, OpenCode ignores v1's.
        written(
            home / "modes" / "mine.md",
            "---\nname: dashpot-worker\ndisable: true\npermissions: []\n---\n",
        ),
    ]

    assert definitions(tmp_path) == (
        dict.fromkeys(off, TURNS_OFF) | {earlier: HOLDS} | dict.fromkeys(on, LIFTS)
    )


def test_an_empty_agent_file_defines_nothing(tmp_path: Path) -> None:
    written(opencode_home() / "agents" / "dashpot-worker.md", "")
    assert definitions(tmp_path) == {}


@pytest.mark.parametrize(
    ("frontmatter", "claimed"),
    [
        ("name: dashpot-worker", True),
        ('"name": "dashpot-worker"  # mine', True),
        ("name: 'dashpot-worker'\r", True),
        ("description: Mine.\nname:   dashpot-worker   ", True),
        ("name: dashpot-worker-2", False),
        ("name: my dashpot-worker", False),
        ("nickname: dashpot-worker", False),
        ("request:\n  name: dashpot-worker", False),
        ("# name: dashpot-worker", False),
        ("description: Mine.\n---\nname: dashpot-worker", False),
        ("---\nname: dashpot-worker", False),
    ],
)
def test_an_agent_files_own_name_decides_which_agent_it_defines(
    tmp_path: Path, frontmatter: str, claimed: bool
) -> None:
    agents = opencode_home() / "agents"
    other = written(agents / "other.md", f"---\n{frontmatter}\n---\n")
    assert (other in definitions(tmp_path)) == claimed


@pytest.mark.parametrize(
    ("frontmatter", "claimed"),
    [
        ("name: other", False),
        ("name:", True),
        ("name: null", True),
        # OpenCode takes any string as the name, an empty one included.
        ('name: ""', False),
    ],
)
def test_an_agent_file_without_a_name_of_its_own_is_named_by_its_path(
    tmp_path: Path, frontmatter: str, claimed: bool
) -> None:
    path = opencode_home() / "agents" / "dashpot-worker.md"
    written(path, f"---\n{frontmatter}\n---\n")
    assert (path in definitions(tmp_path)) == claimed


def test_a_configuration_file_is_read_with_comments_and_trailing_commas(
    tmp_path: Path,
) -> None:
    install(tmp_path)
    path = written(
        opencode_home() / "opencode.jsonc",
        """\ufeff// Mine.
        {
          "$schema": "https://opencode.ai/config.json", /* a
          comment */
          "username": "a \\" // , ] /* name",
          "agents": {
            "dashpot-worker": { "permissions": [], }, // its last comma
          },
        }
        """,
    )
    assert definitions(tmp_path) == {path: HOLDS}


@pytest.mark.parametrize(
    "text",
    [
        '{"model": "a/b"}',
        '{"agents": ["dashpot-worker"]}',
        '{"agents": {"dashpot-worker": null}}',
        '{"agents": {"other": {"description": "dashpot-worker"}}}',
        '{"dashpot-worker": {}} // "agents"',
    ],
)
def test_a_configuration_file_that_defines_no_such_agent_is_not_reported(
    tmp_path: Path, text: str
) -> None:
    written(opencode_home() / "opencode.json", text)
    assert definitions(tmp_path) == {}
    assert unreadable(tmp_path) == []


@pytest.mark.parametrize(
    "content",
    [b"", b'{"agents": ', b"[]", b"{} /* open", b"\xff{}", b"[" * 200_000],
    ids=["empty", "cut off", "no object", "open comment", "not text", "too deep"],
)
def test_a_configuration_file_that_cannot_be_parsed_is_said_to_be_unread(
    tmp_path: Path, content: bytes
) -> None:
    install(tmp_path)
    path = opencode_home() / "opencode.json"
    path.write_bytes(content)
    also = written(opencode_home() / "agents" / "dashpot-worker.md", "Mine.\n")

    (message,) = unreadable(tmp_path)
    assert message.startswith(
        f"warning: could not read OpenCode's configuration file {path}, so cannot "
        "tell whether it defines an agent of Dashpot's: "
    )
    # The rest of the report goes on.
    assert definitions(tmp_path) == {also: LIFTS}
    assert path.read_bytes() == content


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_agent_file_that_cannot_be_read_is_reported_when_its_path_names_the_agent(
    tmp_path: Path,
) -> None:
    install(tmp_path)
    agents = opencode_home() / "agents"
    mine = written(agents / "dashpot-worker.md", "Mine.\n")
    other = written(agents / "other.md", "Mine.\n")
    mine.chmod(0)
    other.chmod(0)

    (message,) = unreadable(tmp_path)
    assert message.startswith(
        f"warning: could not read OpenCode's agent file {mine}, so cannot tell what "
        "it changes in dashpot-worker: "
    )


def test_links_among_the_agent_directories_are_followed_once(tmp_path: Path) -> None:
    install(tmp_path)
    home = opencode_home()
    # The whole directory linked under its other name holds Dashpot's own copy.
    (home / "agents").symlink_to(home / "agent")
    (home / "agent" / "loop").symlink_to(home / "agent")
    shared = written(
        tmp_path / "shared" / "mine.md", "---\nname: dashpot-worker\n---\n"
    )
    (home / "agent" / "team").symlink_to(shared.parent)

    assert definitions(tmp_path) == {
        home / "agent" / "team" / "mine.md": LIFTS,
        home / "agents" / "team" / "mine.md": LIFTS,
    }


@pytest.mark.parametrize("harness", ["codex", "claude-code"])
def test_codex_and_claude_code_install_no_agent(
    harness: Harness, home: Path, tmp_path: Path
) -> None:
    spec = integration(harness)
    config = default_home(harness)
    config.mkdir(parents=True)
    assert agent_file(spec, config, WORKER_AGENT) is None

    installed = install_integration(
        harness, config, command_path=publisher(tmp_path, harness)
    )
    reported = integration_status(
        harness,
        config,
        state_dir=tmp_path / "state",
        current=tmp_path,
        environment=IntegrationEnvironment(environ={}),
    )
    removed = remove_integration(harness, config)

    assert not any(
        "worker agent" in message for message in installed + reported + removed
    )
    assert not list(home.rglob("dashpot-worker.md"))


def test_status_reports_a_missing_agent_and_install_writes_it(
    tmp_path: Path, second: BundledAgent
) -> None:
    install(tmp_path)
    agents = (WORKER_AGENT, second)

    assert f"second agent not installed: no {copy_of(second)}" in status(
        tmp_path, agents
    )

    messages = install(tmp_path, agents)

    assert f"Dashpot worker agent already installed in {copy_of(WORKER_AGENT)}" in (
        messages
    )
    assert f"installed Dashpot second agent in {copy_of(second)}" in messages
    assert copy_of(second).read_bytes() == second.source.read_bytes()


def test_an_edited_managed_agent_is_reported_and_updated(tmp_path: Path) -> None:
    install(tmp_path)
    copy = copy_of(WORKER_AGENT)
    copy.write_text(copy.read_text().replace("mode: subagent", "mode: all"))

    assert (
        f"worker agent update available at {copy}; run 'dashpot integrate "
        "opencode' to repair"
    ) in status(tmp_path)

    messages = install(tmp_path)

    assert f"updated Dashpot worker agent in {copy}" in messages
    assert copy.read_bytes() == WORKER_AGENT.source.read_bytes()
    # No temporary is left where OpenCode would read it as a definition.
    assert sorted(path.name for path in copy.parent.iterdir()) == [copy.name]


def test_an_unmanaged_agent_of_a_bundled_name_is_never_touched(
    tmp_path: Path, second: BundledAgent
) -> None:
    copy = copy_of(WORKER_AGENT)
    copy.parent.mkdir(parents=True)
    # Another bundled agent's marker does not make a file this agent's.
    mine = f"---\n{second.marker}\ndescription: Mine.\n---\n\nMy own worker.\n"
    copy.write_text(mine)
    plugin = opencode_home() / integration("opencode").hooks_file

    with pytest.raises(IntegrationError) as refused:
        install(tmp_path)

    assert str(refused.value) == (
        f"cannot install the Dashpot worker agent at {copy}: an existing agent "
        "is not managed by Dashpot; move it and retry"
    )
    # Refused before anything was written.
    assert not plugin.exists()
    assert not skill_directory(
        integration("opencode"), opencode_home(), ISSUE_WORK_SKILL, os.environ
    ).exists()
    assert copy.read_text() == mine
    assert f"worker agent conflict at {copy}: not managed by Dashpot" in status(
        tmp_path
    )

    messages = remove()

    assert f"left unmanaged worker agent unchanged at {copy}" in messages
    assert copy.read_text() == mine


@pytest.mark.parametrize("shape", ["directory", "dangling link"])
def test_a_path_that_is_no_agent_file_is_a_conflict_left_in_place(
    tmp_path: Path, shape: str
) -> None:
    copy = copy_of(WORKER_AGENT)
    copy.parent.mkdir(parents=True)
    if shape == "directory":
        copy.mkdir()
    else:
        copy.symlink_to(tmp_path / "nowhere.md")

    with pytest.raises(IntegrationError) as refused:
        install(tmp_path)

    assert str(refused.value) == (
        f"cannot install the Dashpot worker agent at {copy}: the path is not a "
        "file; move it and retry"
    )
    assert f"worker agent conflict at {copy}: not managed by Dashpot" in status(
        tmp_path
    )
    assert f"left unmanaged worker agent unchanged at {copy}" in remove()
    assert os.path.lexists(copy)
    assert copy.is_dir() == (shape == "directory")


def test_an_install_refusal_names_every_skill_and_agent_it_cannot_manage(
    tmp_path: Path,
) -> None:
    skill = skill_directory(
        integration("opencode"), opencode_home(), ISSUE_WORK_SKILL, os.environ
    )
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Mine.\n")
    copy = copy_of(WORKER_AGENT)
    copy.parent.mkdir(parents=True)
    copy.write_text("Mine.\n")

    with pytest.raises(IntegrationError) as refused:
        install(tmp_path)

    assert str(refused.value) == (
        f"cannot install the Dashpot Issue work skill at {skill}: an existing "
        "skill is not managed by Dashpot; move it and retry; "
        f"cannot install the Dashpot worker agent at {copy}: an existing agent "
        "is not managed by Dashpot; move it and retry"
    )


def test_an_unreadable_agent_is_refused_reported_and_left_alone(
    tmp_path: Path,
) -> None:
    copy = copy_of(WORKER_AGENT)
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"\xff not an agent Dashpot wrote\n")

    with pytest.raises(IntegrationError, match="not managed by Dashpot"):
        install(tmp_path)

    assert any(
        message.startswith(f"worker agent unreadable at {copy}: ")
        for message in status(tmp_path)
    )
    assert any(
        message.startswith(f"could not inspect Dashpot worker agent at {copy}: ")
        for message in remove()
    )
    assert copy.read_bytes() == b"\xff not an agent Dashpot wrote\n"


def test_an_unreadable_agent_is_neither_dashpots_nor_an_update(
    tmp_path: Path,
) -> None:
    spec = integration("opencode")
    copy = copy_of(WORKER_AGENT)
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"\xff not an agent Dashpot wrote\n")

    # With no plugin, a file Dashpot cannot read to tell is not one left
    # over from a half-removed integration.
    assert integration_presence("opencode").state == "not integrated"

    install(tmp_path, agents=())

    # Refreshing refuses it, so it offers no update, where a missing agent
    # would.
    assert not has_update(spec, opencode_home(), IntegrationEnvironment())
    copy.unlink()
    assert has_update(spec, opencode_home(), IntegrationEnvironment())


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_remove_carries_on_past_an_agent_it_cannot_unlink(tmp_path: Path) -> None:
    install(tmp_path)
    copy = copy_of(WORKER_AGENT)
    plugin = opencode_home() / "plugins" / "dashpot.js"
    copy.parent.chmod(0o555)
    try:
        with pytest.raises(IncompleteRemovalError) as incomplete:
            remove()
    finally:
        copy.parent.chmod(0o755)

    assert str(incomplete.value).startswith(
        f"could not remove Dashpot worker agent from {copy}: [Errno 13] "
    )
    assert str(incomplete.value).endswith(
        "; the rest of the integration is removed, and rerunning 'dashpot "
        "integrate opencode --remove' once that is fixed finishes it"
    )
    assert incomplete.value.messages[0] == f"removed the OpenCode plugin {plugin}"
    assert not plugin.exists()
    skill = skill_directory(
        integration("opencode"), opencode_home(), ISSUE_WORK_SKILL, os.environ
    )
    assert f"removed the Dashpot Issue work skill from {skill}" in (
        incomplete.value.messages
    )
    assert not skill.exists()
    assert WORKER_AGENT.marker in copy.read_text()
    assert remove()[-1] == f"removed the Dashpot worker agent from {copy}"


def test_remove_takes_every_managed_agent_and_keeps_the_users_own(
    tmp_path: Path, second: BundledAgent
) -> None:
    agents = (WORKER_AGENT, second)
    install(tmp_path, agents)
    directory = copy_of(WORKER_AGENT).parent
    theirs = directory / "reviewer.md"
    theirs.write_text("---\ndescription: The user's own agent.\n---\n")

    messages = remove(agents)

    assert f"removed the Dashpot worker agent from {copy_of(WORKER_AGENT)}" in (
        messages
    )
    assert f"removed the Dashpot second agent from {copy_of(second)}" in messages
    assert sorted(path.name for path in directory.iterdir()) == ["reviewer.md"]

    again = remove(agents)

    assert f"Dashpot worker agent is not installed: no {copy_of(WORKER_AGENT)}" in again
    assert f"worker agent not installed: no {copy_of(WORKER_AGENT)}" in status(tmp_path)


def test_every_bundled_agent_file_is_registered_and_marked() -> None:
    names = [agent.name for agent in BUNDLED_AGENTS]
    assert len(set(names)) == len(names)
    assert sorted(f"{name}.md" for name in names) == sorted(
        path.name for path in BUNDLED_AGENTS_ROOT.iterdir()
    )
    for agent in BUNDLED_AGENTS:
        assert agent.source == BUNDLED_AGENTS_ROOT / f"{agent.name}.md"
        lines, _body = frontmatter(agent.source.read_text(encoding="utf-8"))
        assert agent.marker in lines

"""Claude Code's managed mod: installed beside the hooks file, and driven in Node.js.

The driver gives the module the engine interface it uses, with the shapes
Claude Code 2.1.358 gives them, as the #531 trace recorded them (ADR 0223).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dashpot.sessions.integrate import (
    IncompleteIntegrationError,
    IncompleteRemovalError,
    IntegrationEnvironment,
    IntegrationError,
    install_integration,
    integration,
    integration_presence,
    integration_status,
    remove_integration,
)
from dashpot.sessions.integrate.claude_code_mod import render_mod
from dashpot.sessions.integrate.harness import has_update
from test_integrate import claude_home, claude_publisher

NODE = shutil.which("node")
QUIET = IntegrationEnvironment(skills=(), agents=(), environ={})
OFF_EFFECT = (
    "so a permission prompt reads as running, and a turn a goal continues or a "
    "queued prompt starts as waiting; run"
)
not_as_root = pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")


def mod(home: Path) -> Path:
    return home / "skills" / "dashpot-mod"


def files(directory: Path) -> dict[Path, str]:
    return {
        path.relative_to(directory): path.read_text()
        for path in directory.rglob("*")
        if path.is_file()
    }


def install(home: Path, root: Path) -> list[str]:
    return install_integration(
        "claude-code", home, command_path=claude_publisher(root), environment=QUIET
    )


def status(home: Path, root: Path) -> list[str]:
    return integration_status(
        "claude-code", home, state_dir=root / "state", current=root, environment=QUIET
    )


def updatable(home: Path) -> bool:
    return has_update(integration("claude-code"), home, QUIET)


# --- Installation -------------------------------------------------------------


def test_install_writes_the_mod_bound_to_the_helper(tmp_path: Path) -> None:
    home = claude_home(tmp_path)

    messages = install(home, tmp_path)

    command = claude_publisher(tmp_path)
    assert files(mod(home)) == render_mod(command)
    assert f"const HELPER = {json.dumps(str(command))};" in (
        (mod(home) / "hooks" / "register.js").read_text()
    )
    assert messages[1] == (
        f"installed the Claude Code mod in {mod(home)}; a session loads it when it "
        "starts, or on /reload-plugins"
    )
    # Claude Code reads the module by the path its hooks file names.
    (module,) = json.loads((mod(home) / "hooks" / "hooks.json").read_text())["modules"]
    assert (mod(home) / "hooks" / module).is_file()
    manifest = json.loads((mod(home) / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == mod(home).name
    assert not updatable(home)
    reported = status(home, tmp_path)
    assert f"mod installed in {mod(home)}" in reported
    # The hooks and the mod run one publisher, which is reported once.
    assert reported.count(f"hook publisher: {command}") == 1
    assert install(home, tmp_path)[1] == (
        f"Claude Code mod already installed in {mod(home)}"
    )


def test_an_integration_without_the_mod_is_whole_with_an_update(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    # As an earlier Dashpot left it.
    shutil.rmtree(mod(home))

    assert updatable(home)
    presence = integration_presence("claude-code", home, environment=QUIET)
    assert presence.state == "integrated"
    assert (
        f"mod not installed: no {mod(home)}, {OFF_EFFECT} 'dashpot integrate "
        "claude-code' to install it"
    ) in status(home, tmp_path)


@pytest.mark.parametrize("name", ["hooks/register.js", "hooks/hooks.json"])
def test_a_stale_mod_is_reported_and_updated(tmp_path: Path, name: str) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    path = mod(home) / name
    path.write_text(path.read_text() + "\n")

    assert updatable(home)
    assert (
        f"mod update available at {mod(home)}; run 'dashpot integrate claude-code' "
        "to repair"
    ) in status(home, tmp_path)

    messages = install(home, tmp_path)

    assert messages[1].startswith(f"updated the Claude Code mod in {mod(home)}")
    assert files(mod(home)) == render_mod(claude_publisher(tmp_path))


def test_a_mod_missing_a_file_is_repaired(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    shutil.rmtree(mod(home) / ".claude-plugin")

    assert updatable(home)
    install(home, tmp_path)

    assert files(mod(home)) == render_mod(claude_publisher(tmp_path))


def test_a_mod_that_names_no_helper_or_a_missing_one_is_reported(
    tmp_path: Path,
) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    module = mod(home) / "hooks" / "register.js"
    bound = module.read_text()
    gone = tmp_path / "gone" / "dashpot-claude-code-hook"
    module.write_text(bound.replace(str(claude_publisher(tmp_path)), str(gone)))
    assert any(
        line.startswith(f"hook publisher missing at {gone}")
        for line in status(home, tmp_path)
    )

    module.write_text(bound.replace("const HELPER = ", "const HELPER = nothing"))

    assert updatable(home)
    assert (
        f"mod at {mod(home)} names no hook publisher; run 'dashpot integrate "
        "claude-code' to repair"
    ) in status(home, tmp_path)


def test_status_says_when_the_person_turned_the_mod_off(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    settings = home / "settings.json"
    document = json.loads(settings.read_text())
    # As ``claude plugin disable dashpot-mod@skills-dir`` records it.
    document["enabledPlugins"] = {"dashpot-mod@skills-dir": False}
    settings.write_text(json.dumps(document))

    assert (
        f"warning: the mod is turned off in {settings}, {OFF_EFFECT} 'claude plugin "
        "enable dashpot-mod@skills-dir' to turn it on"
    ) in status(home, tmp_path)

    # It is the person's choice, which installing again leaves alone.
    assert not updatable(home)
    install(home, tmp_path)
    kept = json.loads(settings.read_text())["enabledPlugins"]
    assert kept == {"dashpot-mod@skills-dir": False}


@pytest.mark.parametrize("linked", [False, True])
def test_status_says_when_the_users_settings_disable_all_hooks(
    tmp_path: Path, linked: bool
) -> None:
    home = claude_home(tmp_path)
    settings = home / "settings.json"
    named = str(settings)
    if linked:
        managed = tmp_path / "dotfiles.json"
        managed.write_text("{}\n")
        settings.symlink_to(managed)
        named = f"{settings}, a link to {managed}"
    install(home, tmp_path)
    enabled = status(home, tmp_path)
    document = json.loads(settings.read_text())

    # The warning is for ``true`` alone, the one value that means disabled.
    for other in (False, "true", 1):
        settings.write_text(json.dumps({**document, "disableAllHooks": other}))
        assert status(home, tmp_path) == enabled

    settings.write_text(json.dumps({**document, "disableAllHooks": True}))
    disabled = status(home, tmp_path)
    (warning,) = (line for line in disabled if line not in enabled)
    assert warning == (
        f"warning: disableAllHooks is true in {named}, which turns off Dashpot's "
        "hooks and its mod; remove it to turn them on; project, --settings and "
        "managed settings take precedence and can set it either way, and Dashpot "
        "does not read them"
    )
    # It follows what it is about, and changes nothing else in the report.
    assert disabled.index(warning) < disabled.index(f"mod installed in {mod(home)}")
    assert [line for line in disabled if line != warning] == enabled

    # It is the person's choice, which installing again leaves alone.
    assert not updatable(home)
    presence = integration_presence("claude-code", home, environment=QUIET)
    assert presence.state == "integrated"
    install(home, tmp_path)
    assert json.loads(settings.read_text())["disableAllHooks"] is True


def test_status_says_when_the_hooks_of_a_partial_installation_are_disabled(
    tmp_path: Path,
) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    settings = home / "settings.json"
    document = json.loads(settings.read_text())
    del document["hooks"]["Stop"]
    settings.write_text(json.dumps({**document, "disableAllHooks": True}))

    reported = status(home, tmp_path)

    assert any(line.startswith("missing hook events") for line in reported)
    assert any(
        line.startswith(f"warning: disableAllHooks is true in {settings}, ")
        for line in reported
    )


def test_status_says_nothing_of_disabled_hooks_when_none_is_installed(
    tmp_path: Path,
) -> None:
    home = claude_home(tmp_path)
    (home / "settings.json").write_text('{"disableAllHooks": true}\n')

    assert not any("disableAllHooks" in line for line in status(home, tmp_path))


@pytest.mark.parametrize(
    "held_by", ["skill", "module", "binary", "file", "link", "linked hooks"]
)
def test_whatever_else_has_the_mods_name_is_left_alone(
    tmp_path: Path, held_by: str
) -> None:
    home = claude_home(tmp_path)
    directory = mod(home)
    (directory.parent if held_by in {"file", "link"} else directory).mkdir(parents=True)
    if held_by == "skill":
        (directory / "SKILL.md").write_text("mine\n")
    elif held_by in {"module", "binary"}:
        (directory / "hooks").mkdir()
        text = b"mine\n" if held_by == "module" else b"\xff"
        (directory / "hooks" / "register.js").write_bytes(text)
    elif held_by == "linked hooks":
        (tmp_path / "elsewhere").mkdir()
        (directory / "hooks").symlink_to(tmp_path / "elsewhere")
    elif held_by == "file":
        directory.write_text("mine\n")
    else:
        directory.symlink_to(tmp_path / "nowhere")

    # Nothing is written, the hooks included.
    with pytest.raises(IntegrationError, match=f"{directory}.*move it and retry"):
        install(home, tmp_path)
    assert not (home / "settings.json").exists()
    assert any(line.startswith("mod conflict: ") for line in status(home, tmp_path))
    presence = integration_presence("claude-code", home, environment=QUIET)
    assert presence.state == "not integrated"

    messages = remove_integration("claude-code", home, environment=QUIET)

    assert messages[1].startswith(f"left {directory} unchanged: ")
    assert os.path.lexists(directory)


def test_an_integration_kept_from_the_mod_has_no_update_to_make(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    (mod(home) / "hooks" / "register.js").write_text("mine\n")

    assert not updatable(home)


@not_as_root
def test_a_mod_half_written_is_finished_by_the_next_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = claude_home(tmp_path)
    hooks = mod(home) / "hooks"
    hooks.mkdir(parents=True)
    hooks.chmod(0o555)
    try:
        # Refused before anything is written, while that can be told beforehand.
        with pytest.raises(IntegrationError, match=f"{hooks} is not writable"):
            install(home, tmp_path)
        assert not (home / "settings.json").exists()
        monkeypatch.setattr(
            "dashpot.sessions.integrate.writes._unwritable", lambda _directory: None
        )
        with pytest.raises(IncompleteIntegrationError) as incomplete:
            install(home, tmp_path)
    finally:
        hooks.chmod(0o755)
    assert str(incomplete.value).startswith(
        f"could not install the Claude Code mod in {mod(home)}: [Errno 13] "
    )
    assert (home / "settings.json").is_file()

    install(home, tmp_path)

    assert files(mod(home)) == render_mod(claude_publisher(tmp_path))


# --- Removal ------------------------------------------------------------------


def test_remove_takes_the_mod_and_only_what_is_dashpots(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)

    messages = remove_integration("claude-code", home, environment=QUIET)

    assert messages[1] == f"removed the Claude Code mod {mod(home)}"
    assert not mod(home).exists()
    assert remove_integration("claude-code", home, environment=QUIET)[1] == (
        f"Claude Code mod is not installed: no {mod(home)}"
    )

    install(home, tmp_path)
    notes = mod(home) / "hooks" / "notes.md"
    notes.write_text("mine\n")
    remove_integration("claude-code", home, environment=QUIET)
    assert files(mod(home)) == {Path("hooks/notes.md"): "mine\n"}


def test_a_mod_left_without_the_hooks_is_a_partial_integration(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    (home / "settings.json").unlink()

    presence = integration_presence("claude-code", home, environment=QUIET)

    assert presence.state == "partial"
    assert presence.detail is not None
    assert f"the Dashpot mod at {mod(home)}" in presence.detail


@not_as_root
def test_a_mod_that_cannot_be_removed_stays_dashpots(tmp_path: Path) -> None:
    home = claude_home(tmp_path)
    install(home, tmp_path)
    hooks = mod(home) / "hooks"
    hooks.chmod(0o555)
    try:
        with pytest.raises(IncompleteRemovalError) as incomplete:
            remove_integration("claude-code", home, environment=QUIET)
    finally:
        hooks.chmod(0o755)
    assert str(incomplete.value).startswith(
        f"could not remove the Claude Code mod {mod(home)}: [Errno 13] "
    )

    remove_integration("claude-code", home, environment=QUIET)

    assert not mod(home).exists()


# --- The module ---------------------------------------------------------------

DRIVER = """
const { register } = await import(process.argv[2]);
const steps = JSON.parse(process.argv[3]);
const hooks = [];
register((event, hook) => hooks.push([event, hook]));
const byEvent = Object.fromEntries(hooks);
const hook = byEvent["session.state"];
const order = [];
const told = [];
let now;
let result = "written";
const $ = {
  session: {
    id: async () => "the-session",
    cwd: async () => "/work",
    info: async () => ({ state: now }),
  },
  clock: { sleep: async (ms) => { slept.push(ms); now = later ?? now; } },
  process: {
    run: async ([helper, ...rest], { stdin, timeoutMs }) => {
      const event = JSON.parse(stdin);
      told.push({ helper, rest, timeoutMs, ...event });
      order.push(`${event.hook_event_name} starts`);
      await new Promise((done) => setTimeout(done, 20));
      order.push(`${event.hook_event_name} ends`);
      if (result === "rejects") throw new Error("did not start");
      return { exitCode: result === "written" ? 0 : 1, stdout: "", stderr: "" };
    },
  },
};
const slept = [];
const passed = [];
let later;
const running = [];
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
async function* model(e) {
  order.push(`request ${e.index}`);
  yield "chunk";
  if (e.takes) await wait(e.takes);
  if (e.fails) throw new Error("interrupted");
  return { index: e.index, toolUses: e.tools };
}
for (const step of steps) {
  if (step.request) {
    result = step.result ?? "written";
    const { fails, ...e } = step.request;
    try {
      const response = byEvent["turn.step"]($, step.request, model);
      let chunk;
      while (!(chunk = await response.next()).done) passed.push(chunk.value);
      passed.push(chunk.value.index);
    } catch (error) {
      passed.push(error.message);
    }
    order.push(`step ${e.index} over`);
    continue;
  }
  if (step.hook) {
    // The settings' own hooks, which run beneath the mod's.
    const { event, takes, ...e } = step.hook;
    const next = async () => {
      if (takes) await wait(takes);
      order.push(`${event} over`);
      if (e.fails) throw new Error("refused");
      return event;
    };
    next.event = `classic.${event}`;
    const ran = byEvent["classic.*"]($, e, next).catch((error) => error.message);
    // Claude Code goes on beside the hooks of a turn cut short.
    if (takes) running.push(ran);
    else passed.push(await ran);
    continue;
  }
  if (step.complete) {
    const over = byEvent["turn.complete"]($, step.complete, async (e) => e.reason);
    if (step.beside) running.push(over);
    else passed.push(await over);
    continue;
  }
  now = step.state;
  later = step.later;
  result = step.result ?? "written";
  passed.push(await hook($, step.state, async (e) => ({ status: e.status })));
}
await Promise.all(running);
console.log(JSON.stringify({ events: hooks.map(([name]) => name), told, slept, passed, order }));
"""

PROMPT = {"status": "waiting", "waitingFor": "permission prompt"}
BUSY = {"status": "busy"}
IDLE = {"status": "idle"}


def step(state: dict[str, str], **more: Any) -> dict[str, Any]:
    return {"state": state, **more}


@pytest.fixture
def driver(tmp_path: Path) -> tuple[str, ...]:
    """The command that drives the installed module, but for the steps."""
    if NODE is None:
        pytest.skip("needs Node.js")
    home = claude_home(tmp_path)
    install(home, tmp_path)
    module = tmp_path / "register.mjs"
    module.write_text((mod(home) / "hooks" / "register.js").read_text())
    program = tmp_path / "driver.mjs"
    program.write_text(DRIVER)
    return (NODE, str(program), str(module))


def run_driver(driver: tuple[str, ...], *steps: dict[str, Any]) -> dict[str, Any]:
    completed = subprocess.run(
        [*driver, json.dumps(steps)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert (completed.returncode, completed.stderr) == (0, "")
    observed: dict[str, Any] = json.loads(completed.stdout)
    assert observed["events"] == [
        "session.state",
        "classic.*",
        "turn.step",
        "turn.complete",
    ]
    return observed


def drive(driver: tuple[str, ...], *steps: dict[str, Any]) -> dict[str, Any]:
    observed = run_driver(driver, *steps)
    # Every event is passed on, whatever became of the helper.
    assert observed["passed"] == [{"status": one["state"]["status"]} for one in steps]
    return observed


def told(observed: dict[str, Any]) -> list[str]:
    return [one["hook_event_name"] for one in observed["told"]]


def test_the_mod_tells_the_helper_of_a_prompt_and_its_end(
    driver: tuple[str, ...], tmp_path: Path
) -> None:
    observed = drive(driver, step(BUSY), step(PROMPT), step(BUSY), step(IDLE))

    assert told(observed) == ["PermissionAsked", "PermissionReplied"]
    assert observed["told"][0] == {
        "helper": str(claude_publisher(tmp_path)),
        "rest": [],
        "timeoutMs": 10_000,
        "hook_event_name": "PermissionAsked",
        "session_id": "the-session",
        "cwd": "/work",
        "ask_id": "session",
    }


def test_a_prompt_over_at_once_costs_no_helper_run(driver: tuple[str, ...]) -> None:
    observed = drive(driver, step(BUSY), step(PROMPT, later=BUSY), step(BUSY))

    assert told(observed) == []
    assert observed["slept"] == [1_000]


@pytest.mark.parametrize("waiting_for", ["input needed", "sandbox request", None])
def test_another_wait_is_no_permission_prompt(
    driver: tuple[str, ...], waiting_for: str | None
) -> None:
    other = {"status": "waiting"}
    if waiting_for is not None:
        other["waitingFor"] = waiting_for

    assert told(drive(driver, step(other), step(BUSY))) == []


@pytest.mark.parametrize("result", ["refused", "rejects"])
def test_a_helper_that_fails_is_tried_again_at_the_next_change(
    driver: tuple[str, ...], result: str
) -> None:
    # What a failed run wrote is not known, so an answer is told after it too.
    asked = drive(driver, step(PROMPT, result=result), step(PROMPT), step(PROMPT))
    assert told(asked) == ["PermissionAsked", "PermissionAsked"]

    replied = drive(
        driver, step(PROMPT, result=result), step(BUSY, result=result), step(IDLE)
    )
    assert told(replied) == [
        "PermissionAsked",
        "PermissionReplied",
        "PermissionReplied",
    ]


def request(
    index: int, turn: str = "t1", *, tools: int = 0, result: str = "written", **e: Any
) -> dict[str, Any]:
    """One model request of a turn, whose response asks for ``tools`` tools."""
    called = [{"name": "Bash"}] * tools
    return {
        "request": {"turnId": turn, "index": index, "tools": called, **e},
        "result": result,
    }


def complete(reason: str, turn: str = "t1", **e: Any) -> dict[str, Any]:
    return {"complete": {"turnId": turn, "reason": reason, **e}}


def hook(event: str, **e: Any) -> dict[str, Any]:
    """The settings' hooks for one event, which take ``takes`` ms if it is given."""
    return {"hook": {"event": event, **e}}


PROMPTED, STOPPED = hook("UserPromptSubmit"), hook("Stop")
# A prompt's turn, over as the next step begins.
A_TURN = (PROMPTED, request(0), STOPPED, complete("answer"))


def test_the_mod_tells_the_helper_that_a_turn_goes_on_past_its_stop(
    driver: tuple[str, ...], tmp_path: Path
) -> None:
    observed = run_driver(
        driver,
        PROMPTED,
        request(0, tools=1),
        request(1),
        STOPPED,
        # The goal is not met: the same turn asks the model again.
        request(2, tools=1),
        request(3),
        STOPPED,
        request(4),
        STOPPED,
        complete("answer"),
    )

    assert told(observed) == ["TurnContinued", "TurnContinued"]
    assert observed["told"][0] == {
        "helper": str(claude_publisher(tmp_path)),
        "rest": [],
        "timeoutMs": 10_000,
        "hook_event_name": "TurnContinued",
        "session_id": "the-session",
        "cwd": "/work",
        "turn_id": "t1",
    }
    # The request does not wait for the helper, and the step's end does.
    order = observed["order"]
    assert order.index("request 2") < order.index("TurnContinued ends")
    assert order.index("TurnContinued ends") < order.index("step 2 over")


def test_a_queued_prompts_own_turn_is_told_once(driver: tuple[str, ...]) -> None:
    observed = run_driver(
        driver,
        PROMPTED,
        request(0),
        # Queued while the first turn works, which announces the first again.
        PROMPTED,
        STOPPED,
        complete("answer"),
        request(0, "t2", tools=1),
        request(1, "t2"),
        STOPPED,
        complete("answer", "t2"),
    )

    assert [(one["hook_event_name"], one["turn_id"]) for one in observed["told"]] == [
        ("TurnContinued", "t2")
    ]


def test_a_prompt_the_working_turn_takes_in_costs_no_helper_run(
    driver: tuple[str, ...],
) -> None:
    observed = run_driver(
        driver,
        PROMPTED,
        request(0, tools=1),
        PROMPTED,
        request(1),
        STOPPED,
        complete("answer"),
    )

    assert told(observed) == []


def test_a_turn_a_prompt_announced_costs_no_helper_run(
    driver: tuple[str, ...],
) -> None:
    observed = run_driver(
        driver,
        # Loaded in the middle of a turn, the mod does not know what was said.
        request(3, "t0"),
        STOPPED,
        complete("answer", "t0"),
        *A_TURN,
        PROMPTED,
        request(0, "t2"),
        # A subagent's own steps, failure and end.
        request(0, "t3", agentId="a1"),
        hook("StopFailure", agent_id="a1"),
        complete("error", "t3", agentId="a1"),
        request(1, "t2"),
        hook("Interrupt"),
        complete("aborted", "t2"),
        # Nor does a subagent that works on once the turn is over.
        request(0, "t4", agentId="a1"),
        hook("PostToolUse"),
    )

    assert told(observed) == []


@pytest.mark.parametrize("cut", ["Interrupt", "StopFailure"])
def test_a_turn_queued_behind_one_cut_short_is_told_after_its_hooks(
    driver: tuple[str, ...], cut: str
) -> None:
    observed = run_driver(
        driver,
        PROMPTED,
        request(0, tools=1),
        PROMPTED,
        hook(cut, takes=100),
        complete("aborted"),
        request(1, "t2", takes=300),
        STOPPED,
        complete("answer", "t2"),
    )

    assert told(observed) == ["TurnContinued"]
    order = observed["order"]
    assert order.index("request 1") < order.index(f"{cut} over")
    assert order.index(f"{cut} over") < order.index("TurnContinued starts")
    assert order.index("TurnContinued ends") < order.index("Stop over")


def test_a_turn_queued_behind_a_reported_one_is_told_after_the_report_of_its_end(
    driver: tuple[str, ...],
) -> None:
    observed = run_driver(
        driver,
        *A_TURN,
        request(0, "t2", fails=True),
        hook("Interrupt", takes=1),
        # The next turn may begin while the end of this one is told.
        {**complete("aborted", "t2"), "beside": True},
        request(1, "t3", takes=300),
        STOPPED,
        complete("answer", "t3"),
    )

    assert told(observed) == ["TurnContinued", "TurnCutShort", "TurnContinued"]
    order = observed["order"]
    assert order.index("request 1") < order.index("TurnCutShort ends")
    assert order.index("TurnCutShort ends") < (
        len(order) - 1 - order[::-1].index("TurnContinued starts")
    )


def test_a_step_is_not_held_up_by_the_hooks_of_the_turn_before(
    driver: tuple[str, ...],
) -> None:
    # The first step ends while they run, so the next one tells of the turn.
    observed = run_driver(
        driver,
        PROMPTED,
        request(0),
        PROMPTED,
        hook("Interrupt", takes=200),
        complete("aborted"),
        request(1, "t2", tools=1),
        request(2, "t2", takes=600),
        STOPPED,
        complete("answer", "t2"),
    )

    assert told(observed) == ["TurnContinued"]
    order = observed["order"]
    assert order.index("step 1 over") < order.index("Interrupt over")
    assert order.index("Interrupt over") < order.index("TurnContinued starts")

    # Where there is no further step, nothing is told that nothing would end.
    observed = run_driver(
        driver,
        PROMPTED,
        request(0),
        hook("Interrupt", takes=200),
        complete("aborted"),
        request(1, "t2"),
        STOPPED,
        complete("answer", "t2"),
    )
    assert told(observed) == []


@pytest.mark.parametrize("reason", ["aborted", "error", "refusal"])
def test_a_reported_turn_cut_short_is_told_after_its_report(
    driver: tuple[str, ...], reason: str
) -> None:
    observed = run_driver(
        driver,
        *A_TURN,
        request(0, "t2", fails=True),
        complete(reason, "t2"),
    )

    assert told(observed) == ["TurnContinued", "TurnCutShort"]
    order = observed["order"]
    assert order.index("TurnContinued ends") < order.index("TurnCutShort starts")
    assert observed["passed"][-2:] == ["interrupted", reason]


def test_a_reported_turn_over_with_no_stop_is_told(driver: tuple[str, ...]) -> None:
    observed = run_driver(
        driver,
        *A_TURN,
        request(0, "t2"),
        complete("answer", "t2"),
        # It was the end of that turn, so the next is told of too.
        request(0, "t3"),
        STOPPED,
        complete("answer", "t3"),
    )

    assert told(observed) == ["TurnContinued", "TurnCutShort", "TurnContinued"]


@pytest.mark.parametrize("result", ["refused", "rejects"])
def test_a_turn_goes_on_when_its_report_fails(
    driver: tuple[str, ...], result: str
) -> None:
    observed = run_driver(
        driver,
        *A_TURN,
        request(0, "t2", result=result),
        hook("Stop", fails=True),
        complete("answer", "t2"),
    )

    assert observed["passed"][-4:] == ["chunk", 0, "refused", "answer"]

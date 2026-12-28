"""The managed OpenCode terminal plugin, driven in Node.js as a terminal client.

The plugin keeps the Displayed-Session Record of its own client (ADR 0220):
it follows the client's route, refreshes the record only while it is true,
removes it when it cannot be written and when the client closes, clears what
killed clients left, and never lets a failure or a timer reach the client. The
fake client's route and session data take the shapes OpenCode 2.6.7 gives a
terminal plugin, as the #775 trace recorded them.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.model import RecordedHostProcess
from dashpot.sessions.displayed_sessions import (
    DisplayedSessionRecord,
    displayed_sessions_directory,
    fresh_displayed_sessions,
)
from dashpot.sessions.integrate.opencode_plugin import render_terminal_plugin
from dashpot.sessions.processes import (
    ProcessPresent,
    local_process_lookup,
    pid_namespace,
)
from dashpot.sessions.session_panes import SessionPaneError, tmux_pane_switcher
from factories import agent_run
from private_tmux import PrivateTmux

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node.js")

DRIVER = """
import { chmodSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";

// Every interval the plugin starts and does not clear, and a clock to advance.
const intervals = new Set();
const { setInterval: startInterval, clearInterval: endInterval } = globalThis;
globalThis.setInterval = (...args) => { const timer = startInterval(...args); intervals.add(timer); return timer; };
globalThis.clearInterval = (timer) => { intervals.delete(timer); endInterval(timer); };
let ahead = 0;
const monotonic = performance.now.bind(performance);
performance.now = () => monotonic() + ahead;

const { default: plugin } = await import(process.argv[2]);
const scenario = process.argv[3];
const directory = path.join(process.env.XDG_STATE_HOME, "dashpot", "displayed-sessions");
const sleep = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
const until = async (holds, what) => {
  for (const end = Date.now() + 10000; Date.now() < end; await sleep(20)) { const value = holds(); if (value) return value; }
  throw new Error(`timed out: ${what}`);
};
const session = (sessionID) => ({ type: "session", sessionID });
let route = session("ses_root");
let broken = false;
const context = {
  ui: { router: { current() { if (broken) throw new Error("no router"); return route; } } },
  data: { session: { root(id) { if (id === "ses_unread") throw new Error("not loaded"); return id === "ses_child" ? "ses_root" : id; } } },
};
const names = () => { try { return readdirSync(directory).sort(); } catch { return []; } };
const own = () => names().find((name) => name.endsWith(`-${process.pid}.json`));
const file = () => path.join(directory, own());
const read = () => { try { return JSON.parse(readFileSync(file(), "utf8")); } catch { return null; } };
const shows = (id) => until(() => read()?.sessionId === id && read(), `a record of ${id}`);
const gone = () => until(() => !own(), "no record");
const out = {};

if (scenario === "follow") {
  const cleanup = plugin.setup(context);
  out.first = await shows("ses_root");
  out.pid = process.pid;
  out.mode = statSync(file()).mode & 0o777;
  const before = statSync(file());
  await until(() => statSync(file()).mtimeMs > before.mtimeMs, "a refresh");
  out.rewritten = statSync(file()).ino !== before.ino;
  route = session("ses_child");
  out.child = await shows("ses_child");
  route = session("ses_unread");
  out.unread = await shows("ses_unread");
  route = { type: "home" };
  await gone();
  route = { type: "plugin", id: "other", name: "page" };
  await sleep(400);
  out.otherRoute = names();
  route = session("ses_root");
  await shows("ses_root");
  rmSync(file());
  await shows("ses_root");
  cleanup();
  out.afterCleanup = names();
} else if (scenario === "reload") {
  // OpenCode ends the old plugin before it sets the new one up, in one process.
  plugin.setup(context)();
  const cleanup = plugin.setup(context);
  await shows("ses_root");
  cleanup();
  await sleep(600);
  out.afterCleanup = names();
} else if (scenario === "write-fails") {
  const cleanup = plugin.setup(context);
  await shows("ses_root");
  const temporary = path.join(directory, `.${own()}.tmp`);
  mkdirSync(temporary);
  route = session("ses_next");
  await gone();
  rmSync(temporary, { recursive: true });
  await shows("ses_next");
  broken = true;
  await gone();
  broken = false;
  await shows("ses_next");
  cleanup();
} else if (scenario === "removal-fails") {
  const cleanup = plugin.setup(context);
  await shows("ses_root");
  chmodSync(directory, 0o500);
  route = session("ses_next");
  await sleep(400);
  const left = statSync(file()).mtimeMs;
  await sleep(700);
  out.left = read().sessionId;
  out.touched = statSync(file()).mtimeMs !== left;
  chmodSync(directory, 0o700);
  await shows("ses_next");
  chmodSync(directory, 0o500);
  cleanup();
  out.afterCleanup = names().length;
  chmodSync(directory, 0o700);
} else if (scenario === "nothing-works") {
  const cleanup = plugin.setup(context);
  await sleep(700);
  out.names = names();
  cleanup?.();
  plugin.setup(undefined)?.();
  // Even its own start failing is not the client's to hear of.
  const { setInterval } = globalThis;
  globalThis.setInterval = () => { throw new Error("no timers"); };
  out.started = plugin.setup(context) !== undefined;
  globalThis.setInterval = setInterval;
} else if (scenario === "clock-set") {
  const cleanup = plugin.setup(context);
  out.first = (await shows("ses_root")).startedAt;
  writeFileSync(process.env.PS_ANSWER, "Mon Dec 28 04:00:01 2026");
  ahead = 61000;
  await until(() => read()?.startedAt.includes("04:00:01"), "the new start time");
  writeFileSync(process.env.PS_ANSWER, "");
  ahead = 122000;
  await sleep(700);
  out.kept = read().startedAt;
  cleanup();
} else if (scenario === "slow-start") {
  // `ps` does not answer the first time.
  const cleanup = plugin.setup(context);
  await sleep(700);
  out.first = names();
  writeFileSync(process.env.PS_ANSWER, "Mon Dec 28 04:00:00 2026");
  ahead = 3100;
  await shows("ses_root");
  cleanup();
} else if (scenario === "clear") {
  const cleanup = plugin.setup(context);
  await shows("ses_root");
  await sleep(300);
  out.names = names().filter((name) => name !== own());
  cleanup();
} else if (scenario === "hold") {
  plugin.setup(context);
  process.on("SIGUSR2", () => { route = { type: "home" }; });
  await new Promise(() => startInterval(() => {}, 1000));
}
out.intervals = intervals.size;
console.log(JSON.stringify(out));
"""


@pytest.fixture
def driver(tmp_path: Path) -> tuple[str, ...]:
    """The command that drives the shipped plugin, but for the scenario's name."""
    plugin = tmp_path / "tui.mjs"
    plugin.write_text(render_terminal_plugin())
    program = tmp_path / "driver.mjs"
    program.write_text(DRIVER)
    return (str(NODE), str(program), str(plugin))


def drive(driver: tuple[str, ...], scenario: str, **environ: str) -> dict[str, Any]:
    completed = subprocess.run(
        [*driver, scenario],
        env={**os.environ, **environ},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    # Nothing the plugin does may be thrown in the client, or drawn on it.
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout.count("\n") == 1
    observed: dict[str, Any] = json.loads(completed.stdout)
    assert observed.pop("intervals") == 0
    return observed


def test_the_record_follows_the_clients_route(driver: tuple[str, ...]) -> None:
    observed = drive(driver, "follow")

    first = DisplayedSessionRecord.model_validate(observed["first"])
    assert (first.pid, first.pid_namespace) == (observed["pid"], pid_namespace())
    assert (first.session_id, first.root_session_id) == ("ses_root", "ses_root")
    assert observed["mode"] == 0o600
    # A record still true is touched, not written again.
    assert not observed["rewritten"]
    # A Sub-agent's session is recorded with its root.
    assert observed["child"]["rootSessionId"] == "ses_root"
    assert observed["unread"]["rootSessionId"] == "ses_unread"
    assert observed["otherRoute"] == observed["afterCleanup"] == []


def test_a_reload_leaves_no_timer_and_no_record(driver: tuple[str, ...]) -> None:
    assert drive(driver, "reload") == {"afterCleanup": []}


def test_a_route_that_cannot_be_written_removes_the_old_record(
    driver: tuple[str, ...],
) -> None:
    drive(driver, "write-fails")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_a_record_that_cannot_be_removed_either_is_never_refreshed(
    driver: tuple[str, ...],
) -> None:
    assert drive(driver, "removal-fails") == {
        "left": "ses_root",
        "touched": False,
        "afterCleanup": 1,
    }


@pytest.mark.parametrize("missing", ["ps", "state directory"])
def test_a_client_where_nothing_works_runs_on(
    driver: tuple[str, ...], tmp_path: Path, missing: str
) -> None:
    state = tmp_path / "state"
    if missing == "ps":
        observed = drive(
            driver, "nothing-works", XDG_STATE_HOME=str(state), PATH=str(tmp_path)
        )
    else:
        state.write_text("a file\n")
        observed = drive(driver, "nothing-works", XDG_STATE_HOME=str(state))
    assert observed == {"names": [], "started": False}


def test_the_start_time_is_read_again_as_the_clock_can_be_set(
    driver: tuple[str, ...], tmp_path: Path
) -> None:
    observed = drive(
        driver, "clock-set", **answering(tmp_path, "Mon Dec 28  04:00:00 2026\n")
    )

    # Rendered as Dashpot renders a start time, and kept when ``ps`` fails.
    assert observed == {
        "first": "Mon Dec 28 04:00:00 2026",
        "kept": "Mon Dec 28 04:00:01 2026",
    }


def test_a_first_start_time_that_does_not_come_is_asked_for_again_soon(
    driver: tuple[str, ...], tmp_path: Path
) -> None:
    observed = drive(driver, "slow-start", **answering(tmp_path, ""))

    assert observed == {"first": []}


def answering(tmp_path: Path, started_at: str) -> dict[str, str]:
    """An environment whose ``ps`` answers what a scenario last wrote."""
    answer = tmp_path / "answer"
    answer.write_text(started_at)
    ps = tmp_path / "bin" / "ps"
    ps.parent.mkdir()
    ps.write_text(f'#!/bin/sh\n[ "$LC_ALL $TZ" = "C UTC" ] && cat {answer}\n')
    ps.chmod(0o755)
    return {
        "PS_ANSWER": str(answer),
        "PATH": f"{ps.parent}:{os.environ['PATH']}",
    }


def test_a_starting_client_clears_what_killed_ones_left(
    driver: tuple[str, ...],
) -> None:
    directory = displayed_sessions_directory()
    directory.mkdir(parents=True)
    with subprocess.Popen(["true"]) as ended:
        ended.wait()
    namespace = "".join(filter(str.isdigit, pid_namespace() or "")) or "0"
    dead = f"{namespace}-{ended.pid}.json"
    live = f"{namespace}-{os.getpid()}.json"
    # Another user's process, which may not be signalled, is no dead one.
    foreign = f"{namespace}-1.json"
    elsewhere = f"1-{ended.pid}.json"
    forgotten = "1-1.json"
    for name in (
        dead,
        f".{dead}.tmp",
        live,
        foreign,
        elsewhere,
        forgotten,
        "notes.json",
    ):
        (directory / name).write_text("{}")
    two_days_ago = time.time() - 2 * 24 * 60 * 60
    os.utime(directory / forgotten, (two_days_ago, two_days_ago))
    os.utime(directory / "notes.json", (two_days_ago, two_days_ago))

    observed = drive(driver, "clear")

    # One of another PID namespace cannot be told dead, only long abandoned.
    assert observed["names"] == sorted([live, foreign, elsewhere, "notes.json"])


def test_enter_finds_the_pane_of_the_client_that_shows_the_session(
    driver: tuple[str, ...], private_tmux: PrivateTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmux = private_tmux
    dashboard = tmux.run("display-message", "-p", "-t", "dash", "#{pane_id}")
    tmux.attach("dash")
    server_pid = tmux.run("display-message", "-p", "#{pid}")
    monkeypatch.setenv("TMUX", f"{tmux.socket},{server_pid},0")
    monkeypatch.setenv("TMUX_PANE", dashboard)
    show = tmux_pane_switcher(os.environ, 10)
    command = " ".join(f"'{part}'" for part in (*driver, "hold"))
    state = os.environ["XDG_STATE_HOME"]
    client = tmux.run(
        *("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "dash"),
        *("-e", f"XDG_STATE_HOME={state}", "bash --noprofile --norc -i"),
    )
    tmux.run("send-keys", "-t", client, command, "Enter")
    records = displayed_sessions_directory()
    tmux.wait_until(lambda: bool(fresh_displayed_sessions(records)), "no record")
    (record,) = fresh_displayed_sessions(records)
    # The Host Process is a server with no terminal of its own.
    server = local_process_lookup(os.getpid())
    assert isinstance(server, ProcessPresent)
    run = agent_run("work:one", harness="opencode").model_copy(
        update={
            "session_id": "ses_root",
            "host_process": RecordedHostProcess(
                pid=os.getpid(), started_at=server.identity.started_at
            ),
        }
    )

    def shown() -> set[str]:
        return set(tmux.shown().values())

    show(run)
    assert shown() == {client}
    tmux.run("select-window", "-t", dashboard)

    # Stopped by job control, its record is fresh for a moment yet.
    tmux.run("send-keys", "-t", client, "C-z")
    tmux.wait_until(lambda: stopped(record.pid), "never stopped")
    with pytest.raises(SessionPaneError, match="dashpot integrate opencode"):
        show(run)
    tmux.run("send-keys", "-t", client, "fg", "Enter")
    tmux.wait_until(lambda: not stopped(record.pid), "never continued")
    tmux.wait_until(lambda: bool(fresh_displayed_sessions(records)), "no record")
    show(run)
    assert shown() == {client}
    tmux.run("select-window", "-t", dashboard)

    # A killed one leaves its record.
    os.kill(record.pid, 9)
    tmux.wait_until(lambda: not alive(record.pid), "never ended")
    assert stat.S_ISREG(next(records.glob("*.json")).stat().st_mode)
    with pytest.raises(SessionPaneError, match="dashpot integrate opencode"):
        show(run)
    assert shown() == {dashboard}


def stopped(pid: int) -> bool:
    asked = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return asked.stdout.startswith("T")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True

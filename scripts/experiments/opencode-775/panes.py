"""Drive Dashpot's own code inside the Issue #775 fixture, for ``run.mjs``.

``install`` and ``remove`` integrate OpenCode in the fixture's configuration
directory, bound to a helper that does nothing. ``show`` presses ``Enter`` on
each session it is given, as the dashboard whose pane ``TMUX_PANE`` names, and
answers which pane that dashboard's tmux client was then on, or the refusal.
Every directory comes from the fixture's environment, and it refuses to run
where that is not the fixture's.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from dashpot.core.model import AgentRun, RecordedHostProcess
from dashpot.sessions.displayed_sessions import displayed_sessions_directory
from dashpot.sessions.integrate import install_integration, remove_integration
from dashpot.sessions.processes import (
    ProcessTerminal,
    pid_namespace,
    process_terminal,
)
from dashpot.sessions.session_panes import SessionPaneError, tmux_pane_switcher


def tmux(*arguments: str) -> str:
    return subprocess.run(
        ["tmux", *arguments], check=True, capture_output=True, text=True
    ).stdout.strip()


def records(directory: Path) -> list[dict[str, object]]:
    """Every file as it stands, with its age, before ``Enter`` reads it."""
    try:
        files = sorted(directory.iterdir())
    except FileNotFoundError:
        return []
    now = time.time()
    return [
        {
            "file": file.name,
            "ageMs": round((now - file.stat().st_mtime) * 1000),
            "mode": oct(file.stat().st_mode & 0o777),
            "record": json.loads(file.read_text()),
        }
        for file in files
        if file.is_file()
    ]


def agent_run(session: str, host: int | None) -> AgentRun:
    """The session's Agent Run, on the server that hosts it."""
    started = process_terminal(host) if host is not None else None
    recorded = (
        RecordedHostProcess(
            pid=host, started_at=started.started_at, pid_namespace=pid_namespace()
        )
        if host is not None and isinstance(started, ProcessTerminal)
        else None
    )
    return AgentRun(
        id=session,
        harness="opencode",
        process_or_session=session,
        state="waiting",
        observation_target="/fixture",
        observation_project_id="project:fixture",
        branch="main",
        issue_id=None,
        issue_reference_hint=None,
        working_directory="/fixture",
        last_activity_at=None,
        session_id=session,
        host_process=recorded,
    )


def show(sessions: dict[str, tuple[str, int | None]]) -> dict[str, object]:
    """Press ``Enter`` on each session in turn, from the dashboard's own pane."""
    dashboard = os.environ["TMUX_PANE"]
    client = tmux("list-clients", "-F", "#{client_name}")
    home = tmux("display-message", "-p", "-t", dashboard, "#{session_id}:#{window_id}")
    switcher = tmux_pane_switcher(os.environ, 10)
    answers: dict[str, object] = {}
    for label, (session, host) in sessions.items():
        before = records(displayed_sessions_directory())
        reason = None
        try:
            switcher(agent_run(session, host))
        except SessionPaneError as exc:
            reason = str(exc)
        shown = tmux("list-clients", "-F", "#{pane_id}")
        answers[label] = {
            "shown": None if shown == dashboard else shown,
            "reason": reason,
            "records": before,
        }
        tmux("switch-client", "-c", client, "-t", home)
    return answers


def main() -> None:
    root = Path(os.environ["SPIKE_ROOT"]).resolve()
    configuration = Path(os.environ["XDG_CONFIG_HOME"]).resolve() / "opencode"
    for directory in (Path.home(), configuration, displayed_sessions_directory()):
        if not directory.resolve().is_relative_to(root):
            raise SystemExit(f"{directory} is outside the fixture")
    match sys.argv[1]:
        case "install":
            helper = root / "bin" / "dashpot-opencode-hook"
            answer: object = install_integration(
                "opencode", configuration, command_path=helper
            )
        case "remove":
            answer = remove_integration("opencode", configuration)
        case _:
            answer = show(json.load(sys.stdin))
    print(json.dumps(answer))


if __name__ == "__main__":
    main()

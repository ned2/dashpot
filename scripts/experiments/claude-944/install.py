"""Install Dashpot's Claude Code integration in a fixture, bound to a given publisher.

``dashpot integrate`` refuses a publisher in a linked Worktree, so the runner
names a wrapper of its own instead, outside every Git tree. All else is what
the command does. Prints the hooks it wrote.

    python install.py <configuration directory> <publisher> [--remove]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dashpot.sessions.integrate import (
    install_integration,
    integration_status,
    remove_integration,
)

home, command = Path(sys.argv[1]), Path(sys.argv[2])
if "--remove" in sys.argv:
    messages = remove_integration("claude-code", home)
else:
    messages = install_integration("claude-code", home, command_path=command)
settings = home / "settings.json"
hooks = json.loads(settings.read_text())["hooks"] if settings.is_file() else {}
status = [
    line
    for line in integration_status("claude-code", home, records=False, failed_runs=())
    if "hook" in line or "installed in" in line
]
print(json.dumps({"messages": messages, "hooks": hooks, "status": status}))

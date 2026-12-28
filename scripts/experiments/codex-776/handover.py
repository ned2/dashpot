"""PROTOTYPE for Issue #776: pass a terminal between two clients without a word.

A shell writes over the screen when a client dies in it: its notice, its prompt
and the next command. This stands for a program that starts clients and writes
nothing, so the first frame a second client finds is exactly the one the dead
client left.

    python handover.py start <first command> -- <second command>
    python handover.py resume <first command> -- <second command>

``start`` runs the first command, and the second once the first has ended.
``resume`` runs the first in a job of its own; when it stops, runs the second
the same way; and when that ends, continues the first in the foreground.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys


def job(command: list[str]) -> int:
    """Start a command as the foreground job of this terminal."""
    pid = os.fork()
    if pid == 0:
        os.setpgid(0, 0)
        os.tcsetpgrp(0, os.getpid())
        signal.signal(signal.SIGTTOU, signal.SIG_DFL)
        os.execvp(command[0], command)
    return pid


def main() -> int:
    """Run the two commands in the order the mode asks for."""
    mode, words = sys.argv[1], sys.argv[2:]
    cut = words.index("--")
    first, second = words[:cut], words[cut + 1 :]
    if mode == "start":
        subprocess.run(first, check=False)
        return subprocess.run(second, check=False).returncode
    # Handing the terminal over from the background would stop this process.
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    kept = job(first)
    os.waitpid(kept, os.WUNTRACED)
    os.waitpid(job(second), 0)
    os.tcsetpgrp(0, kept)
    os.killpg(kept, signal.SIGCONT)
    os.waitpid(kept, 0)
    os.tcsetpgrp(0, os.getpgrp())
    return 0


if __name__ == "__main__":
    sys.exit(main())

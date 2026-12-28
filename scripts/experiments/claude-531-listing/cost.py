"""Run one command and report what it cost, for the Issue #531 listing run.

Usage: cost.py [--evict FILE] COMMAND [ARGUMENT ...]

Prints one JSON object: the command's wall and CPU time, its peak resident
memory, the blocks it read from disk, its exit status and its standard
output. ``--evict`` first drops FILE from the page cache, for a cold start.
"""

from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import time


def main(arguments: list[str]) -> None:
    """Run the command the arguments name and print its cost."""
    if arguments[0] == "--evict":
        descriptor = os.open(arguments[1], os.O_RDONLY)
        os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
        os.close(descriptor)
        arguments = arguments[2:]
    began = time.monotonic()
    done = subprocess.run(
        arguments, stdin=subprocess.DEVNULL, capture_output=True, timeout=60
    )
    wall = time.monotonic() - began
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(
        json.dumps(
            {
                "wallMs": round(wall * 1000, 1),
                "cpuMs": round((used.ru_utime + used.ru_stime) * 1000, 1),
                "peakKB": used.ru_maxrss,
                "blocksRead": used.ru_inblock,
                "exit": done.returncode,
                "stdout": done.stdout.decode(errors="replace"),
            }
        )
    )


if __name__ == "__main__":
    main(sys.argv[1:])

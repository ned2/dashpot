"""Start the installed commands: load the module one runs, then run it.

Loading builds many objects that live as long as the process and frees
almost none, so Python's cyclic garbage collector, which looks through them
again and again while they load, only costs time. Each command here loads
its module with the collector paused and leaves what it loaded out of later
collections (ADR 0190). Nothing else belongs in this module, since whatever
it imports is loaded before the pause.
"""

from __future__ import annotations

import gc
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def loading() -> Generator[None]:
    """Pause garbage collection while modules load, and keep them out of it after."""
    collecting = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        if collecting:
            gc.enable()


def dashpot() -> int:
    """Run the ``dashpot`` command line."""
    with loading():
        from .cli import main
    return main()


def codex_hook() -> int:
    """Run the Codex hook publisher."""
    with loading():
        from .hook import main
    return main()


def claude_code_hook() -> int:
    """Run the Claude Code hook publisher."""
    with loading():
        from .hook import claude_code_main
    return claude_code_main()


def opencode_hook() -> int:
    """Run the OpenCode hook publisher."""
    with loading():
        from .hook import opencode_main
    return opencode_main()

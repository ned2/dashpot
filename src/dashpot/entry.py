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
import io
import sys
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
    """Run the Codex hook publisher, unless the event is a report that changes nothing.

    Codex waits for this hook after every model request, so that is settled
    before the publisher loads (ADR 0226).
    """
    with loading():
        from .sessions.turn_reports import needs_no_publisher
    given = sys.stdin.buffer.read()
    if needs_no_publisher(given):
        return 0
    with loading():
        from .hook import main
    return main(io.TextIOWrapper(io.BytesIO(given), encoding="utf-8"))


def claude_code_hook() -> int:
    """Run the Claude Code hook publisher, or answer the tool call the event asks about.

    Claude Code waits for that answer before it runs the command, so it is
    given before the publisher loads (ADR 0253).
    """
    with loading():
        from .sessions.work_refusal import pending_tool_call, refusal
    given = sys.stdin.buffer.read()
    call = pending_tool_call(given)
    if call is not None:
        answer = refusal(call)
        if answer is not None:
            print(answer)
        return 0
    with loading():
        from .hook import claude_code_main
    return claude_code_main(io.TextIOWrapper(io.BytesIO(given), encoding="utf-8"))


def opencode_hook() -> int:
    """Run the OpenCode hook publisher."""
    with loading():
        from .hook import opencode_main
    return opencode_main()

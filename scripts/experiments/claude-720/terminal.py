"""Run one command on a pseudo-terminal of its own, relayed through standard streams."""

import fcntl
import os
import pty
import select
import signal
import struct
import sys
import termios


def main() -> None:
    """Relay until the command's terminal closes, or end the command on SIGTERM."""
    child, terminal = pty.fork()
    if child == 0:
        os.execvp(sys.argv[1], sys.argv[1:])
    fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))

    def end(_signal: int, _frame: object) -> None:
        os.kill(child, signal.SIGTERM)

    signal.signal(signal.SIGTERM, end)
    sources = [0, terminal]
    while True:
        ready, _, _ = select.select(sources, [], [])
        try:
            if 0 in ready:
                typed = os.read(0, 65536)
                if typed:
                    os.write(terminal, typed)
                else:
                    sources.remove(0)
            if terminal in ready:
                os.write(1, os.read(terminal, 65536))
        except OSError:
            break
    os.waitpid(child, 0)


if __name__ == "__main__":
    main()

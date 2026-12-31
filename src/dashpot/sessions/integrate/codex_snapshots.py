"""Warn of a credential Codex's shell snapshots leave where it can be read.

Codex saves the environment each thread starts with to a file under
``shell_snapshots`` in its configuration directory, tokens included. Other
users of the machine can often read it, and a Codex process that is killed
leaves it behind (ADR 0261).

The files hold credentials, so what this module reads of one goes no further
than ``_credential_names``: its report names variables and modes, and no
message or exception holds a value or a line of a file.
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import stat
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from ...core.text import counted
from ..processes import OwnProcesses, OwnProcessList

# What one report examines at most. A snapshot holds the shell's functions
# too, so an ordinary one can run to several hundred kilobytes.
FILES_EXAMINED = 1000
FILE_BYTES = 4 * 1024 * 1024
TOTAL_BYTES = 64 * 1024 * 1024
# How much older than a process a file must be to predate it. ``ps`` works a
# start time out to the second, from a boot time that can shift by one.
START_SLACK_SECONDS = 5
NAMES_SHOWN = 8
# The names Codex's own default exclusion takes to be credentials.
CREDENTIAL_WORDS = ("KEY", "SECRET", "TOKEN")
SNAPSHOT_ADVICE = (
    'see "Risks in each harness": '
    "https://github.com/ned2/dashpot/blob/main/docs/installation.md"
    "#risks-in-each-harness"
)

# ``<thread id>.<nonce>.sh``, and the name it is written under first.
_SNAPSHOT_NAME = re.compile(r".+\.(?:sh|tmp-\d+)")
# The exports are a snapshot's last section, after functions, options and
# aliases, whose text could hold anything.
_EXPORTS = re.compile(rb"^# exports(?: .*)?\n", re.MULTILINE)
_DECLARATION = re.compile(
    rb"(?:declare|typeset|export)(?: -[A-Za-z0-9]+)*+ ([A-Za-z_][A-Za-z0-9_]*+)"
    rb"(?=[= \n]|\Z)"
)
# An export with no value, or an empty one, gives nothing away. Nor does a
# reference, ``"${NAME-}"``, which Codex writes for a value it keeps elsewhere:
# inside a value, bash and zsh escape the ``$``.
_NO_VALUE = re.compile(
    rb"(?:=(?:\"\"|\$?''|\"\$\{[A-Za-z_][A-Za-z0-9_]*-\}\")?)?(?=\n|\Z)"
)
# The rest of a declaration, past any newline inside bash's or zsh's quotes, so
# that no line of a value is ever taken for a declaration.
_REST = re.compile(
    rb"(?:[^'\"\\$\n]++"
    rb"|\\[\s\S]"
    rb"|\$(?!')"
    rb"|\$'(?:[^'\\]++|\\[\s\S])*+'"
    rb"|'[^']*+'"
    rb"|\"(?:[^\"\\]++|\\[\s\S])*+\""
    rb")*+(?:\n|\Z)"
)


@dataclass(frozen=True, slots=True)
class _Snapshot:
    """One snapshot file, as its directory entry describes it."""

    path: Path
    mode: int
    modified: float


@dataclass(frozen=True, slots=True)
class _Finding:
    """A snapshot that holds credential-named variables, and which ones."""

    snapshot: _Snapshot
    names: frozenset[str]


def shell_snapshot_status(directory: Path, own_processes: OwnProcessList) -> list[str]:
    """Report the snapshots in ``directory`` that expose a credential-named variable.

    One is exposed where other users can read it, or where it is older than
    every Codex process of this user, so that none of them could have written
    it. Nothing is said when none is, and what could not be told is said to
    be so. A file that is neither is never opened. Nothing is changed.
    """
    unread: Counter[str] = Counter()
    try:
        snapshots = _snapshots(directory, unread)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        return [
            "could not tell whether a Codex shell snapshot exposes a credential: "
            f"cannot list {directory}: {exc.strerror}"
        ]
    unknown: list[str] = []
    shared = {one for one in snapshots if one.mode & stat.S_IROTH}
    try:
        if shared and not _others_reach(directory):
            shared = set()
    except OSError as exc:
        shared = set()
        unknown.append(
            "could not tell whether other users can read the Codex shell "
            f"snapshots in {directory}: {exc.strerror}"
        )
    left: set[_Snapshot] = set()
    if snapshots:
        # Listed after the files, so the writer of each file seen is listed
        # too unless it has exited.
        running = own_processes()
        if isinstance(running, OwnProcesses):
            left = _left_behind(snapshots, running)
        else:
            unknown.append(
                f"could not tell whether the Codex shell snapshots in {directory} "
                "outlived their threads: this user's processes could not be listed "
                f"({running.reason})"
            )
    findings = _findings([one for one in snapshots if one in shared | left], unread)
    return [
        *_shared_report(directory, [one for one in findings if one.snapshot in shared]),
        *_left_report(directory, [one for one in findings if one.snapshot in left]),
        *unknown,
        *_unread_report(directory, unread),
    ]


def _snapshots(directory: Path, unread: Counter[str]) -> list[_Snapshot]:
    """The snapshot files in ``directory``, newest first; raises ``OSError``."""
    found: list[_Snapshot] = []
    with os.scandir(directory) as entries:
        for entry in islice(entries, FILES_EXAMINED):
            if not _SNAPSHOT_NAME.fullmatch(entry.name):
                continue
            try:
                status = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue  # Its thread has just ended.
            if stat.S_ISREG(status.st_mode):
                found.append(
                    _Snapshot(
                        Path(entry.path), stat.S_IMODE(status.st_mode), status.st_mtime
                    )
                )
        if next(entries, None) is not None:
            unread[f"or more past the first {FILES_EXAMINED} files"] += 1
    return sorted(found, key=lambda one: one.modified, reverse=True)


def _others_reach(directory: Path) -> bool:
    """Whether any user may search ``directory`` and every directory above it."""
    resolved = directory.resolve(strict=True)
    return all(
        path.stat().st_mode & stat.S_IXOTH for path in (resolved, *resolved.parents)
    )


def _left_behind(
    snapshots: Sequence[_Snapshot], running: OwnProcesses
) -> set[_Snapshot]:
    """The snapshots older than every running Codex process, or all when none runs."""
    # Any process named for Codex counts, helpers included: one too many only
    # withholds a warning.
    oldest = min(
        (
            process.started_at.timestamp()
            for process in running.processes
            if Path(process.command).name.lower().startswith("codex")
        ),
        default=float("inf"),
    )
    return {one for one in snapshots if one.modified < oldest - START_SLACK_SECONDS}


def _findings(snapshots: Sequence[_Snapshot], unread: Counter[str]) -> list[_Finding]:
    """Those of ``snapshots`` that hold a credential-named variable, within the limits."""
    findings: list[_Finding] = []
    remaining = TOTAL_BYTES
    for snapshot in snapshots:
        limit = min(FILE_BYTES, remaining)
        try:
            content = _content(snapshot.path, limit + 1)
        except FileNotFoundError:
            continue  # Its thread has just ended.
        except OSError:
            unread["that cannot be opened"] += 1
            continue
        remaining -= min(len(content), remaining)
        if len(content) > limit:
            unread["past the size Dashpot reads"] += 1
            continue
        names, whole = _credential_names(content)
        if names:
            findings.append(_Finding(snapshot, names))
        if not whole:
            unread["not in a form Dashpot can read"] += 1
    return findings


def _content(path: Path, size: int) -> bytes:
    """At most ``size`` bytes of a file, raising ``OSError`` for anything else.

    A pipe put in the file's place is neither waited on nor read.
    """
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with open(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        return stream.read(size)


def _credential_names(content: bytes) -> tuple[frozenset[str], bool]:
    """The credential-named variables a snapshot gives a value, and whether it was all read.

    Reading stops at the first thing that is not a declaration as bash or zsh
    writes one, such as the end of a file cut short inside a value.
    """
    names: set[str] = set()
    section = _EXPORTS.search(content)
    if section is None:
        return frozenset(), False
    position = section.end()
    while position < len(content):
        declared = _DECLARATION.match(content, position)
        if declared is None:
            return frozenset(names), False
        name = declared[1].decode("ascii")
        if any(word in name.upper() for word in CREDENTIAL_WORDS) and not (
            _NO_VALUE.match(content, declared.end())
        ):
            names.add(name)
        rest = _REST.match(content, declared.end())
        if rest is None:
            return frozenset(names), False
        position = rest.end()
    return frozenset(names), True


def _shared_report(directory: Path, findings: Sequence[_Finding]) -> list[str]:
    if not findings:
        return []
    them = "it" if len(findings) == 1 else "them"
    return [
        f"{_described(directory, findings)}, and other users of this machine can "
        f"read {them}: run 'chmod 700 {shlex.quote(str(directory))}'; "
        f"{SNAPSHOT_ADVICE}"
    ]


def _left_report(directory: Path, findings: Sequence[_Finding]) -> list[str]:
    if not findings:
        return []
    them = "it" if len(findings) == 1 else "them"
    return [
        f"{_described(directory, findings)}, and no running Codex process seen here "
        f"could have written {them}: delete {them} unless a Codex elsewhere, as in a "
        f"container, uses that directory; {SNAPSHOT_ADVICE}"
    ]


def _described(directory: Path, findings: Sequence[_Finding]) -> str:
    """How many snapshots hold which variables, under which modes."""
    names = sorted(frozenset[str]().union(*(one.names for one in findings)))
    shown = ", ".join(names[:NAMES_SHOWN])
    if len(names) > NAMES_SHOWN:
        shown += f" and {len(names) - NAMES_SHOWN} more"
    modes = ", ".join(sorted({f"{one.snapshot.mode:04o}" for one in findings}))
    holds = "holds" if len(findings) == 1 else "hold"
    return (
        f"{counted(len(findings), 'Codex shell snapshot')} in {directory} {holds} "
        f"{shown} (mode {modes})"
    )


def _unread_report(directory: Path, unread: Counter[str]) -> list[str]:
    if not unread:
        return []
    reasons = ", ".join(f"{count} {reason}" for reason, count in unread.items())
    return [
        "could not tell which variables some Codex shell snapshots in "
        f"{directory} hold: {reasons}"
    ]

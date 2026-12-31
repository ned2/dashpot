"""Refuse an absolute local path in tracked text files and pushed commits.

The Repository is public, and a path quoted from the machine it was written on
publishes a person's username and the layout of their files. Three kinds are
refused: a path under a home directory whose name is not one of
``PLACEHOLDER_NAMES``, the same path as Claude Code names a directory after it,
with dashes for separators, and a path in a Claude Code scratchpad. A name
outside that set is refused whoever it belongs to, so no contributor is named
here.

    uv run --locked python scripts/check_local_paths.py <file> [file ...]
    uv run --locked python scripts/check_local_paths.py --tracked
    uv run --locked python scripts/check_local_paths.py --pushed <revision>

The ``local-paths`` pre-commit hook passes the files. A gzipped file, as a
large trace is, is read uncompressed. The traces recorded before this check are
exempt by name, each only from the rules it breaks: documents record their
hashes, so they cannot be rewritten. The lists are closed. A new trace is
redacted instead.

Git runs no commit hook for ``git commit --no-verify``, nor for a commit a
rebase replays, so the pre-push gate (``check_quality.py``) checks again.
``--tracked`` reads every tracked file of the checkout, which there is the
pushed revision's own. ``--pushed`` reads what each commit of the push adds,
and its message, because a push publishes every commit: a path that a later
commit removes is still in the Branch's history, where no later commit can take
it back.

Not read are symlink targets, file names, and the messages of annotated tags.
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import subprocess
import sys
import zlib
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# The names a home directory in an example may have, whatever their case. Two
# hold a space, for the tests that need a path with one.
PLACEHOLDER_NAMES = (
    "a person",
    "agent",
    "example",
    "me",
    "person",
    "some one",
    "someone",
    "u",
    "user",
    "x",
)

# A separator as text holds it: plain, escaped as in JSON, or percent-encoded.
SEPARATOR = r"(?:/|\\/|%2[Ff])"
# Where an absolute path can begin. After a word, a dot, `~` or a closing
# bracket it continues another path, as `$ROOT/home/…` does. The last letter
# of an escape, such as the `n` of a trace's `\n` or the `m` of a colour code, is
# no such word. Looked for where a rule's pattern matched, not as part of it,
# which would be slower.
START = re.compile(r"(?<![\w.~})])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{2})|(?<=[\[;\d]m)")

PLACEHOLDER = rf"(?i:{'|'.join(PLACEHOLDER_NAMES)})"
DASHED_PLACEHOLDER = PLACEHOLDER.replace(" ", "-")


def traces(*names: str) -> frozenset[str]:
    """The tracked names of retained traces."""
    return frozenset(f"docs/spikes/measurements/{name}" for name in names)


@dataclass(frozen=True, slots=True)
class Rule:
    """One kind of local path: how to find it and what to write instead."""

    pattern: re.Pattern[str]
    placeholder: str
    exempt: frozenset[str]


RULES = (
    Rule(
        pattern=re.compile(
            rf"{SEPARATOR}(?:home|Users){SEPARATOR}"
            rf"(?!{PLACEHOLDER}(?![.-]*\w))\w+(?:[.-]+\w+)*"
        ),
        placeholder="$HOME, ~ or /home/example",
        exempt=traces(
            "issue-148-claude-trace.jsonl",
            "issue-148-codex-trace.jsonl",
            "issue-160-claude-trace.jsonl",
            "issue-160-codex-trace.jsonl",
            "issue-269-codex-trace.jsonl",
            "issue-279-claude-trace.jsonl",
            "issue-345-claude-2.1.280-trace.jsonl",
            "issue-345-claude-2.1.285-trace.jsonl",
        ),
    ),
    # Where the name ends is lost with its separator, so only its first word is
    # read. An option such as `--home-dir` is no path, while a second dash after a
    # word is a separator too: the name can sit inside another dashed path.
    Rule(
        pattern=re.compile(
            rf"-(?:(?<!--)|(?<=\w--))(?:home|Users)-(?!{DASHED_PLACEHOLDER}(?!\w))\w+"
        ),
        placeholder="-home-example",
        exempt=traces(
            "issue-279-claude-trace.jsonl",
            "issue-345-claude-2.1.280-trace.jsonl",
            "issue-345-claude-2.1.285-trace.jsonl",
            "issue-479-claude-2.1.287-trace.jsonl.gz",
            "issue-479-claude-2.1.289-trace.jsonl.gz",
            "issue-479-opencode-trace.jsonl",
        ),
    ),
    Rule(
        pattern=re.compile(
            rf"{SEPARATOR}(?:private{SEPARATOR})?tmp{SEPARATOR}claude-\d+{SEPARATOR}"
        ),
        placeholder="$SCRATCHPAD",
        exempt=traces(
            "issue-279-claude-trace.jsonl",
            "issue-345-claude-2.1.280-trace.jsonl",
            "issue-345-claude-2.1.285-trace.jsonl",
            "issue-479-opencode-trace.jsonl",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class LocalPath:
    """A refused path: where it is, and no more of its line than the path."""

    line: int
    found: str
    rule: Rule


def local_paths(text: str, rules: Sequence[Rule] = RULES) -> list[LocalPath]:
    """Each local path a text holds, once per line, in line order."""
    return sorted(
        {
            LocalPath(text.count("\n", 0, match.start()) + 1, match[0], rule)
            for rule in rules
            for match in rule.pattern.finditer(text)
            if START.match(text, match.start())
        },
        key=lambda path: (path.line, path.found),
    )


def text_in(name: str, content: bytes) -> str | None:
    """The text a file holds, uncompressed, or None when binary or not UTF-8."""
    if name.endswith(".gz"):
        try:
            content = gzip.decompress(content)
        except (OSError, EOFError, zlib.error):
            return None
    if b"\0" in content:
        return None
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def text_of(path: Path) -> str | None:
    """The text of a file on disk, as ``text_in`` reads it."""
    return text_in(path.name, path.read_bytes())


def rules_for(name: str) -> list[Rule]:
    """The rules a tracked file is held to: all but those it is exempt from."""
    tracked = PurePosixPath(name).as_posix()
    return [rule for rule in RULES if tracked not in rule.exempt]


def refusal(name: str | None, path: LocalPath) -> str:
    """The line that refuses one local path in the file named, or in a message."""
    place = f"message line {path.line}" if name is None else f"{name}:{path.line}"
    return f"{place}: local path {path.found}: write {path.rule.placeholder} instead"


def refusals(names: Sequence[str]) -> Iterator[str]:
    """One line for each local path in the files named, relative to the checkout."""
    for name in names:
        text = text_of(Path(name))
        if text is None:
            continue
        for path in local_paths(text, rules_for(name)):
            yield refusal(name, path)


def tracked_files() -> list[str]:
    """Every tracked regular file present in the checkout at the working directory."""
    listed = subprocess.check_output(["git", "ls-files", "-z"])
    names = dict.fromkeys(os.fsdecode(name) for name in listed.split(b"\0") if name)
    # The commit hook is given no symlink or submodule either.
    return [
        name for name in names if Path(name).is_file() and not Path(name).is_symlink()
    ]


@dataclass(frozen=True, slots=True)
class Change:
    """One file a commit changed, with its content there and in each parent."""

    commit: str
    name: str
    blob: str
    parent_blobs: tuple[str, ...]


def unpublished_commits(revision: str, published: str | None) -> list[str]:
    """The commits a push of ``revision`` publishes, oldest first.

    They are those no Remote-Tracking Branch reaches, of any remote, less those
    ``published``, a commit the remote is known to have, reaches. With neither,
    as for a remote never fetched, that is the revision's whole history.
    """
    known = [] if published is None else [published]
    return subprocess.check_output(
        [
            "git",
            "rev-list",
            "--topo-order",
            "--reverse",
            revision,
            "--not",
            "--remotes",
            *known,
            "--",
        ],
        text=True,
    ).split()


def changes(commits: Sequence[str]) -> Iterator[Change]:
    """Each regular file the commits add or change, commit by commit.

    A root commit adds every file it holds. A merge changes only the files
    that differ from every parent's: any other is as a parent has it, and
    what a parent of the push added is that commit's own change.
    """
    listed = subprocess.run(
        [
            "git",
            "diff-tree",
            "--stdin",
            "-r",
            "-c",
            "--root",
            "--raw",
            "-z",
            "--no-abbrev",
            "--no-renames",
        ],
        input="".join(f"{commit}\n" for commit in commits).encode(),
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    fields = iter(listed.split(b"\0"))
    commit = ""
    for field in fields:
        entry = field.decode()
        if not entry.startswith(":"):
            commit = entry
            continue
        # One colon for each parent, then the modes and the blobs: each
        # parent's in turn, and last the commit's own.
        described = entry.lstrip(":")
        parents = len(entry) - len(described)
        columns = described.split()
        modes, blobs = columns[: parents + 1], columns[parents + 1 : 2 * parents + 2]
        name = os.fsdecode(next(fields))
        if is_regular(modes[-1]):
            yield Change(
                commit=commit,
                name=name,
                blob=blobs[-1],
                parent_blobs=tuple(
                    blob
                    for mode, blob in zip(modes[:-1], blobs[:-1], strict=True)
                    if is_regular(mode)
                ),
            )


def is_regular(mode: str) -> bool:
    """Whether a Git file mode is a regular file's, not a symlink's or submodule's."""
    return mode.startswith("100")


@contextmanager
def object_reader() -> Generator[Callable[[str], bytes]]:
    """A function reading one Git object at a time, all through one process."""
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as process:
        requests, answers = process.stdin, process.stdout
        assert requests is not None and answers is not None

        def read(name: str) -> bytes:
            requests.write(f"{name}\n".encode())
            requests.flush()
            _name, _kind, size = answers.readline().split()
            content = answers.read(int(size))
            answers.read(1)
            return content

        yield read


@dataclass(frozen=True, slots=True)
class PushRefusal:
    """A local path one commit of a push adds to a file, or has in its message."""

    commit: str
    # The file's, or None for the commit's message.
    name: str | None
    path: LocalPath


def message_refusals(commits: Sequence[str]) -> Iterator[PushRefusal]:
    """Each local path in the commits' own messages, in the order of the commits."""
    with object_reader() as read:
        for commit in commits:
            # The headers end at the first empty line. A message in another
            # encoding is still read, since a path is mostly ASCII.
            message = read(commit).partition(b"\n\n")[2].decode(errors="replace")
            for path in local_paths(message):
                yield PushRefusal(commit, None, path)


def file_refusals(commits: Sequence[str]) -> Iterator[PushRefusal]:
    """Each local path the commits add, in the order of the commits.

    A line that a parent's version of the file already holds is not this
    commit's: it is refused at the commit that added it, or a remote has it.
    """
    with object_reader() as read:
        for change in changes(commits):
            text = text_in(change.name, read(change.blob))
            if text is None:
                continue
            found = local_paths(text, rules_for(change.name))
            if not found:
                continue
            before = {
                line
                for blob in change.parent_blobs
                for line in (text_in(change.name, read(blob)) or "").split("\n")
            }
            lines = text.split("\n")
            for path in found:
                if lines[path.line - 1] not in before:
                    yield PushRefusal(change.commit, change.name, path)


def push_refusals(commits: Sequence[str]) -> list[PushRefusal]:
    """Each local path the commits publish, commit by commit, its message first."""
    return sorted(
        [*message_refusals(commits), *file_refusals(commits)],
        key=lambda refused: commits.index(refused.commit),
    )


def rewrite_advice(refused: Sequence[PushRefusal]) -> str:
    """What to do about a push refused for these, the oldest commit's first."""
    commit = refused[0].commit
    has_parent = subprocess.run(
        ["git", "rev-parse", "--quiet", "--verify", f"{commit}^"],
        stdout=subprocess.DEVNULL,
        check=False,
    )
    start = "--root" if has_parent.returncode else f"{commit[:12]}^"
    lines = [
        "",
        "A push publishes every commit in it, so a later commit that removes the "
        "path does not help.",
        "Rewrite each commit named above on the Branch that holds it, for example "
        f"with `git rebase -i --rebase-merges {start}`, then push again.",
    ]
    if any(each.name is not None for each in refused):
        lines.append(
            "For a file, mark the commit `edit`, or for a merge add `break` after "
            "its line."
        )
    if any(each.name is None for each in refused):
        lines.append(
            "For a message, mark the commit `reword`, or for a merge change `-C` to "
            "`-c` on its line."
        )
    lines.append(
        "If a remote has the commit already, run `git fetch` for that remote first."
    )
    return "\n".join(lines)


def main(arguments: Sequence[str] | None = None) -> int:
    """Print each refusal, failing when there is one."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("files", nargs="*", help="files, relative to the checkout")
    parser.add_argument(
        "--tracked", action="store_true", help="read every tracked file"
    )
    parser.add_argument(
        "--pushed",
        metavar="REVISION",
        help="read what each commit adds, and its message, that a push of this "
        "revision publishes",
    )
    parser.add_argument(
        "--published",
        metavar="COMMIT",
        help="with --pushed, a commit the remote is known to have",
    )
    options = parser.parse_args(arguments)
    names = [*options.files, *(tracked_files() if options.tracked else [])]
    found = list(refusals(names))
    if options.pushed is not None:
        commits = unpublished_commits(options.pushed, options.published)
        refused = push_refusals(commits)
        found += [
            f"commit {each.commit[:12]}: {refusal(each.name, each.path)}"
            for each in refused
        ]
        if refused:
            found.append(rewrite_advice(refused))
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

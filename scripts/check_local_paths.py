"""Refuse an absolute local path in the tracked text files named.

The Repository is public, and a path quoted from the machine it was written on
publishes a person's username and the layout of their files. Three kinds are
refused: a path under a home directory whose name is not one of
``PLACEHOLDER_NAMES``, the same path as Claude Code names a directory after it,
with dashes for separators, and a path in a Claude Code scratchpad. A name
outside that set is refused whoever it belongs to, so no contributor is named
here.

    uv run --locked python scripts/check_local_paths.py <file> [file ...]

The ``local-paths`` pre-commit hook passes the files. A gzipped file, as a
large trace is, is read uncompressed. The traces recorded before this check are
exempt by name, each only from the rules it breaks: documents record their
hashes, so they cannot be rewritten. The lists are closed. A new trace is
redacted instead.
"""

from __future__ import annotations

import argparse
import gzip
import re
import sys
import zlib
from collections.abc import Iterator, Sequence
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


def text_of(path: Path) -> str | None:
    """A file's text, uncompressed, or None when it is binary or not UTF-8."""
    content = path.read_bytes()
    if path.suffix == ".gz":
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


def refusals(names: Sequence[str]) -> Iterator[str]:
    """One line for each local path in the files named, relative to the checkout."""
    for name in names:
        text = text_of(Path(name))
        if text is None:
            continue
        tracked = PurePosixPath(name).as_posix()
        rules = [rule for rule in RULES if tracked not in rule.exempt]
        for path in local_paths(text, rules):
            yield (
                f"{name}:{path.line}: local path {path.found}: "
                f"write {path.rule.placeholder} instead"
            )


def main(arguments: Sequence[str] | None = None) -> int:
    """Print each refusal, failing when there is one."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("files", nargs="*", help="files, relative to the checkout")
    found = list(refusals(parser.parse_args(arguments).files))
    for refusal in found:
        print(refusal, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

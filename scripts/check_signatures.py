"""Refuse a push of unsigned commits.

``main`` accepts only signed commits. GitHub still takes an unsigned one on a
Branch, passes its Pull Request's checks, and then blocks the merge without
saying why.

    uv run --locked python scripts/check_signatures.py --pushed <revision>

The pre-push gate (``check_quality.py``) runs this on the commits a push
publishes, the same ones ``check_local_paths.py`` reads. A commit is signed
here when its own headers hold a signature. No key is looked for and no
signature is verified, so the answer is the same on every machine, and whether
GitHub accepts the signature is left to GitHub.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from check_local_paths import object_reader, unpublished_commits

# The header of a signature, by the length of the commit's name: Git has one for
# each hash a repository can use, SHA-1 or SHA-256.
SIGNATURE_HEADERS = {40: b"gpgsig", 64: b"gpgsig-sha256"}


@dataclass(frozen=True, slots=True)
class Commit:
    """What a commit's own headers say of its parents and of its signature."""

    name: str
    parents: tuple[str, ...]
    signed: bool


def parse_commit(name: str, content: bytes) -> Commit:
    """Read the headers of a commit object.

    They end at the first empty line, so a signature the message quotes is not
    read. Neither is that of a tag the commit merged, which the ``mergetag``
    header holds: a header's further lines each begin with a space.
    """
    headers = [
        line.partition(b" ")[::2]
        for line in content.partition(b"\n\n")[0].split(b"\n")
        if not line.startswith(b" ")
    ]
    return Commit(
        name=name,
        parents=tuple(value.decode() for key, value in headers if key == b"parent"),
        signed=any(key == SIGNATURE_HEADERS[len(name)] for key, _value in headers),
    )


def read_commits(names: Sequence[str]) -> list[Commit]:
    """Read each commit named, in the order given."""
    with object_reader() as read:
        return [parse_commit(name, read(name)) for name in names]


def to_sign(commits: Sequence[Commit]) -> list[Commit]:
    """The unsigned commits and every descendant of one, which must follow it.

    The commits are all those of a push, each after its parents. A signed
    commit beside an unsigned one, on another side of a merge, stays as it is.
    """
    names: set[str] = set()
    for commit in commits:
        if not commit.signed or not names.isdisjoint(commit.parents):
            names.add(commit.name)
    return [commit for commit in commits if commit.name in names]


def signing_command(commits: Sequence[Commit]) -> str:
    """The command that signs these commits again, as ``to_sign`` lists them.

    A rebase does that for a Branch without a merge. It would make a merge
    again, without what was changed by hand in it, and could replay commits of
    ``main`` that the merge brought in. So where there is one, each commit is
    written again as it is, starting from the parents that are not among them.
    """
    if all(len(commit.parents) < 2 for commit in commits):
        base = commits[0].parents[0][:12] if commits[0].parents else "--root"
        return f"git rebase --force-rebase --gpg-sign {base}"
    rewritten = {commit.name for commit in commits}
    kept = dict.fromkeys(
        parent[:12]
        for commit in commits
        for parent in commit.parents
        if parent not in rewritten
    )
    return " ".join(
        [
            "FILTER_BRANCH_SQUELCH_WARNING=1 git filter-branch -f",
            "--commit-filter 'git commit-tree -S \"$@\"' HEAD",
            *(["--not", *kept] if kept else []),
        ]
    )


def refusals(commits: Sequence[Commit]) -> list[str]:
    """A line for each unsigned commit and how to sign it, or nothing.

    The commits are all those of a push, each after its parents.
    """
    unsigned = [commit for commit in commits if not commit.signed]
    if not unsigned:
        return []
    return [
        *(f"commit {commit.name[:12]}: not signed" for commit in unsigned),
        "",
        "`main` accepts only signed commits, and a later signed commit does not "
        "help. On the Branch that holds them, at the top of its checkout, sign "
        "them and the commits after them, then push again:",
        "",
        f"    {signing_command(to_sign(commits))}",
        "",
        "That changes no file, so the coverage evidence still stands.",
    ]


def main(arguments: Sequence[str] | None = None) -> int:
    """Print each unsigned commit of a push, failing when there is one."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument(
        "--pushed",
        metavar="REVISION",
        required=True,
        help="read the commits that a push of this revision publishes",
    )
    parser.add_argument(
        "--published", metavar="COMMIT", help="a commit the remote is known to have"
    )
    options = parser.parse_args(arguments)
    found = refusals(
        read_commits(unpublished_commits(options.pushed, options.published))
    )
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

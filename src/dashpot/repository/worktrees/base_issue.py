"""Check that a new Worktree's base holds the Local Issue it is created for.

The base is a commit, so its Local Issue documents are read as Git objects,
with nothing checked out. They are found where the Local Markdown Issue Source
finds them in a checkout, and parsed by its parser. It is not a complete read
of that source: Git's filters are not run, and a Number or Identity that two
documents share is not looked for
([ADR 0248](../../../../docs/adr/0248-refuse-a-worktree-base-that-does-not-hold-its-local-issue.md)).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from ...core.commands import nonzero_exit_fails
from ...core.git import Git, GitError, last_stderr_line
from ...core.issue_profile import IssueProfile
from ...issues.local_markdown_issues import parse_local_markdown_issue
from ...project.project_config import LocalMarkdownIssueSourceConfig, ProjectConfig

_SYMLINK = "120000"
_REGULAR_FILES = frozenset({"100644", "100755"})

# As many links as Linux follows in one path before it calls them a loop.
_MAX_LINKS = 40

_PATCHED_BLOB = re.compile(r"index 0+\.\.([0-9a-f]+)")
_ADDED_LINES = re.compile(r"@@ -0,0 \+1(?:,([0-9]+))? @@")


@dataclass(frozen=True, slots=True)
class _Entry:
    """One file, link or submodule of the base's tree."""

    mode: str
    oid: str


def check_base_holds_issue(
    git: Git,
    issue: IssueProfile,
    base_config: ProjectConfig,
    base_label: str,
    base_commit: str,
) -> list[str]:
    """Refuse a base whose Local Issue documents lack the Issue's identity.

    ``base_label`` names the base in a refusal. The documents are the ones the
    base's own Project configuration names. The Issue is found by its
    identity, so a document renamed since the base still holds it. A document
    that cannot be read or parsed is refused by name whether or not another
    holds the Issue, since it fails every complete read of the Issue Source.
    """
    source = base_config.issue_source
    named = f"Local Issue {issue.reference} ({issue.id})"
    if not isinstance(source, LocalMarkdownIssueSourceConfig):
        return [
            f"{base_label} takes its Issues from GitHub, so it does not hold {named}; "
            f"choose a --base that holds it"
        ]
    try:
        entries = _tree(git, base_commit)
        resolved = _resolve(git, entries, source.path)
        documents, refusals = _documents(git, entries, resolved)
    except GitError as exc:
        return [
            f"cannot read the Local Issue documents of {source.path} at "
            f"{base_label}: {_reason(exc)}"
        ]
    refusals = [f"{base_label}: {refusal}" for refusal in refusals]
    contents: dict[str, str] = {}
    if documents:
        try:
            contents = _contents(git, base_commit, documents.values())
        except GitError as exc:
            # Git names the object it could not read, not its document.
            unread = [
                path
                for path, blob in documents.items()
                if entries[blob].oid in exc.stderr
            ]
            return [
                *refusals,
                f"cannot read {', '.join(unread) or source.path} at "
                f"{base_label}: {_reason(exc)}",
            ]
    held = False
    for path, blob in documents.items():
        oid = entries[blob].oid
        content = contents.get(oid)
        if content is None:
            # Its name is not UTF-8, so Git was asked for another.
            refusals.append(f"{base_label}: {path}: Local Issue cannot be read")
            continue
        if _is_lossy(content, oid):
            refusals.append(f"{base_label}: {path}: Local Issue is not UTF-8 text")
            continue
        try:
            found = parse_local_markdown_issue(
                content, project_id=base_config.project_id, path=path
            )
        # The parser lets through what JSON raises for a number too long, or
        # nesting too deep, to decode.
        except (ValueError, RecursionError) as exc:
            refusals.append(f"{base_label}: {path}: {exc}")
            continue
        held = held or found.id == issue.id
    if held or refusals:
        return refusals
    return [
        f"{base_label} does not hold {named}: no document of {source.path} there has "
        f"its identity, and a session there could never opt into its work; commit "
        f"and push the Issue, or choose a --base that holds it"
    ]


def _reason(error: GitError) -> str:
    return last_stderr_line(error.stderr) or error.detail


def _output(git: Git, *args: str) -> str:
    """Exactly what a Git command that must succeed printed.

    ``Git.text`` strips it, and white space here is part of a path or document.
    """
    with nonzero_exit_fails(GitError):
        result = git.run(*args)
    if result.returncode != 0:
        raise GitError(
            args, git.root, returncode=result.returncode, stderr=result.stderr
        )
    return result.stdout


def _tree(git: Git, commit: str) -> dict[str, _Entry]:
    """Every file, link and submodule of a commit, by its path."""
    entries: dict[str, _Entry] = {}
    listed = _output(git, "ls-tree", "-r", "-z", "--full-tree", commit)
    for record in listed.split("\0"):
        if record:
            facts, _, path = record.partition("\t")
            mode, _, oid = facts.split(" ")
            entries[path] = _Entry(mode, oid)
    return entries


def _documents(
    git: Git, entries: Mapping[str, _Entry], source: str | None
) -> tuple[dict[str, str], list[str]]:
    """The blob path of each document at the resolved ``source``, and what is refused.

    A ``source`` that is no file holds the ``*.md`` below it. A document that
    is a link has the blob its target names, which a checkout would read.
    """
    if source is None:
        return {}, ["the configured Local Issue path links outside the Repository"]
    if source in entries:
        paths = [source]
    else:
        directory = f"{source}/" if source else ""
        paths = sorted(
            path
            for path, entry in entries.items()
            if path.startswith(directory)
            and path.endswith(".md")
            and entry.mode in {*_REGULAR_FILES, _SYMLINK}
        )
    documents: dict[str, str] = {}
    refusals: list[str] = []
    for path in paths:
        blob = _resolve(git, entries, path)
        entry = None if blob is None else entries.get(blob)
        if blob is not None and entry is not None and entry.mode in _REGULAR_FILES:
            documents[path] = blob
        else:
            refusals.append(f"{path}: Local Issue is not a file of the Repository")
    return documents, refusals


def _resolve(git: Git, entries: Mapping[str, _Entry], path: str) -> str | None:
    """Follow a tree path's links; None when they leave the Repository or loop."""
    resolved: list[str] = []
    pending = list(reversed(PurePosixPath(path).parts))
    links = 0
    while pending:
        part = pending.pop()
        if part == "..":
            if not resolved:
                return None
            resolved.pop()
            continue
        resolved.append(part)
        entry = entries.get("/".join(resolved))
        if entry is None or entry.mode != _SYMLINK:
            continue
        links += 1
        target = PurePosixPath(_output(git, "cat-file", "blob", entry.oid))
        if target.is_absolute() or links > _MAX_LINKS:
            return None
        resolved.pop()
        pending.extend(reversed(target.parts))
    return "/".join(resolved)


def _contents(git: Git, commit: str, paths: Collection[str]) -> dict[str, str]:
    """The text of each path's blob at a commit, by object id, from one Git command.

    It is read from the patch that adds the files to an empty tree. In a
    partial clone Git fetches all that a patch lacks at once, where ``git
    show`` asks the remote for each blob in turn.
    """
    algorithm = _object_hash(commit)
    empty_tree = hashlib.new(algorithm, b"tree 0\0", usedforsecurity=False)
    patch = _output(
        git,
        *("diff-tree", "-r", "-p", "--full-index", "--text"),
        *(empty_tree.hexdigest(), commit, "--"),
        *(f":(top,literal){path}" for path in dict.fromkeys(paths)),
    )
    contents: dict[str, str] = {}
    oid = ""
    # ``splitlines`` would also split at characters a document may hold.
    lines = iter(patch.split("\n"))
    for line in lines:
        if blob := _PATCHED_BLOB.fullmatch(line):
            oid = blob[1]
            # An empty file has no lines to follow.
            contents[oid] = ""
        elif added := _ADDED_LINES.fullmatch(line):
            count = int(added[1] or 1)
            contents[oid] = "".join(f"{next(lines)[1:]}\n" for _ in range(count))
        elif line == r"\ No newline at end of file":
            contents[oid] = contents[oid].removesuffix("\n")
    return contents


def _is_lossy(content: str, oid: str) -> bool:
    """Whether a blob held bytes that are not UTF-8, which reading Git replaced.

    A document may hold the replacement character itself, so the blob's id
    decides.
    """
    if "\ufffd" not in content:
        return False
    data = content.encode()
    blob = hashlib.new(_object_hash(oid), usedforsecurity=False)
    blob.update(f"blob {len(data)}\0".encode() + data)
    return blob.hexdigest() != oid


def _object_hash(oid: str) -> str:
    """The hash a Repository names its objects by, told by an id's length."""
    return "sha1" if len(oid) == 40 else "sha256"

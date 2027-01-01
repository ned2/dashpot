"""Tell which repository a push to a remote reaches, and spell pushes of one Branch.

A remote can push to another repository than it fetches from, by a
``pushurl`` or a ``pushInsteadOf`` rule, and then the Remote-Tracking Branch a
Cleanup judges is no evidence of what the deletion reaches
([ADR 0281](../../../../docs/adr/0281-show-and-recheck-where-a-remote-branch-deletion-goes.md)).
"""

from __future__ import annotations

from ...core.git import Git
from ...core.shell import shell_command
from ...core.urls import url_without_credentials
from ..refs import LOCAL_REF_PREFIX
from .targets import CleanupTarget

# What keeps a push to the one refspec it names, whatever a person's Git
# configuration says: ``push.followTags`` would publish tags nobody selected,
# and a remote refusing one would make the push read as refused, while
# ``push.recurseSubmodules=only`` would skip the refspec and still exit 0.
ONE_BRANCH_ONLY = ("--no-follow-tags", "--recurse-submodules=no")


def push_urls(git: Git, remote: str) -> list[str]:
    """Each URL a push to ``remote`` reaches, as Git rewrites it, without credentials."""
    return _urls(git, "--push", "--all", remote)


def fetch_url(git: Git, remote: str) -> str | None:
    """The URL a fetch of ``remote`` reads, as Git rewrites it, without credentials."""
    return next(iter(_urls(git, remote)), None)


def _urls(git: Git, *args: str) -> list[str]:
    listed = git.maybe("remote", "get-url", *args)
    return [
        url_without_credentials(line.strip())
        for line in (listed or "").splitlines()
        if line.strip()
    ]


def destination_note(target: CleanupTarget) -> str | None:
    """Name where the deletion of a Branch at a remote goes, and if that is elsewhere."""
    if target.push_destination is None:
        return None
    note = f"push destination: {target.push_destination}"
    if target.pushed_elsewhere:
        note += (
            f", but {target.ref} is fetched from {target.fetched_from}; check that "
            f"both are the same repository"
        )
    return note


def recreate_command(remote: str, name: str, commit: str) -> str:
    """The command that puts back the Branch ``name`` at a remote, and nothing else."""
    return shell_command(
        "git", "push", *ONE_BRANCH_ONLY, remote, f"{commit}:{LOCAL_REF_PREFIX}{name}"
    )


def check_command(target: CleanupTarget, refname: str) -> str:
    """The command that asks where the deletion was pushed whether it has ``refname``.

    ``git ls-remote REMOTE`` asks the URL it fetches from. Another push
    destination is spelled as the question that yields it, since its URL may
    hold a credential.
    """
    remote = target.remote or ""
    if not target.pushed_elsewhere:
        return shell_command("git", "ls-remote", "--heads", remote, refname)
    url = shell_command("git", "remote", "get-url", "--push", remote)
    return f'git ls-remote --heads "$({url})" {shell_command(refname)}'

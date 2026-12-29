"""Fetch the remotes of one Repository Anchor on explicit invocation.

Observation never fetches ([ADR 0005]); this module is one of the dashboard's
named mutations, beside Cleanup on ``x`` ([ADR 0019]). It runs on the ``f``
key, and only against the Repository Anchor whose refs supplied the current
Branch observation ([ADR 0014]).

The Git invocation is ``git fetch --prune -- <remote>`` once per configured
remote, in ``git remote`` order, rather than a single ``git fetch --all``:
one call per remote attributes a failure to the remote that failed and lets
the others finish, so a partial failure is never reported as success.
``--prune`` drops the Remote-Tracking Branches that remote has deleted. No
refspec is passed, so each remote's configured refspec decides what arrives;
Dashpot never fetches a remote it did not configure. Every call runs under
a named mutation's bound, non-interactively: ``GIT_TERMINAL_PROMPT=0`` stops
Git's own credential prompt, and the runner denies the command a controlling
terminal so an SSH prompt fails instead of taking over the screen.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..core.git import (
    Git,
    GitError,
    git_runner,
    last_stderr_line,
    mutation_timeout,
)
from .refs import configured_remotes

FETCH_ENVIRONMENT: dict[str, str] = {"GIT_TERMINAL_PROMPT": "0"}


@dataclass(frozen=True, slots=True)
class RemoteFetch:
    """What fetching one remote came to."""

    remote: str
    ok: bool
    # The one-line reason when the fetch failed; empty for a success.
    detail: str = ""
    # Not ``ok``, but not known to have failed either: Git was given up on, and
    # may have moved refs or, never being killed, may still move them.
    unknown: bool = False


@dataclass(frozen=True, slots=True)
class FetchReport:
    """What one explicit fetch did at one Repository Anchor.

    ``refusal`` is set when nothing was fetched at all: no remote is
    configured, or the remotes could not be listed. Otherwise every remote
    has its own result, in the order Git listed them.
    """

    anchor: str
    remotes: tuple[RemoteFetch, ...] = ()
    refusal: str | None = None

    @property
    def fetched(self) -> tuple[str, ...]:
        return tuple(result.remote for result in self.remotes if result.ok)

    @property
    def failed(self) -> tuple[RemoteFetch, ...]:
        return tuple(result for result in self.remotes if not result.ok)

    @property
    def moved(self) -> bool:
        """Whether refs moved, or may have: some remote answered or is unknown."""
        return any(result.ok or result.unknown for result in self.remotes)

    @property
    def headline(self) -> str:
        """What to call a report that is not a success."""
        if self.failed and all(result.unknown for result in self.failed):
            return "Fetch outcome unknown"
        return "Fetch failed"

    @property
    def succeeded(self) -> bool:
        """Every configured remote was fetched and pruned."""
        return self.refusal is None and not self.failed

    def summary(self) -> str:
        """One line for a toast or Diagnostic: what happened, remote by remote."""
        if self.refusal is not None:
            return self.refusal
        fetched = ", ".join(self.fetched)
        parts = [f"fetched and pruned {fetched}"] if fetched else []
        for word, unknown in (("failed", False), ("outcome unknown for", True)):
            named = "; ".join(
                f"{item.remote}: {item.detail}"
                for item in self.failed
                if item.unknown is unknown
            )
            if named:
                parts.append(f"{word} {named}")
        return "; ".join(parts)


RemoteFetcher = Callable[[Path], FetchReport]


def fetch_remotes(anchor: Path, *, git: Git) -> FetchReport:
    """Fetch and prune every configured remote of the Repository at ``anchor``.

    ``git`` must be a non-interactive adapter (see :func:`remote_fetcher`);
    it is retargeted at the anchor so the caller's root does not matter.
    """
    scoped = git.at(anchor)
    try:
        remotes = configured_remotes(scoped)
    except GitError as exc:
        return FetchReport(str(anchor), refusal=f"cannot list remotes: {exc.detail}")
    if not remotes:
        return FetchReport(str(anchor), refusal="no remote is configured")
    results: list[RemoteFetch] = []
    for remote in remotes:
        try:
            result = scoped.run("fetch", "--prune", "--", remote)
        except GitError as exc:
            unknown = exc.failure == "command-timed-out"
            results.append(RemoteFetch(remote, False, exc.detail, unknown=unknown))
            continue
        if result.returncode != 0:
            results.append(
                RemoteFetch(
                    remote, False, last_stderr_line(result.stderr) or "git fetch failed"
                )
            )
            continue
        results.append(RemoteFetch(remote, True))
    return FetchReport(str(anchor), tuple(results))


def remote_fetcher(timeout: float) -> RemoteFetcher:
    """The production fetcher: a non-interactive Git adapter under a mutation's bound.

    A Remote Fetch is a named mutation, so a dashboard exit lets it finish
    rather than interrupting it as it would an observation, and each command
    is given :func:`~dashpot.core.git.mutation_timeout` rather than the
    Git timeout ``timeout``. Each fetch's adapter is rooted at the anchor it
    fetches, so the fetcher never reads the working directory, which may be
    gone.
    """
    bound = mutation_timeout(timeout)
    runner = git_runner(FETCH_ENVIRONMENT, non_interactive=True, interruptible=False)
    return lambda anchor: fetch_remotes(anchor, git=Git(anchor, bound, runner))

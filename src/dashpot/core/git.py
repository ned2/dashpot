"""Run Git for one Repository Anchor through a single adapter.

Every module that asks Git a question goes through :class:`Git`, so the
return-code and stderr handling, the ``%00`` field discipline for
``for-each-ref``, and the rule that a failure is never reported as an
absence each live in exactly one place. Every production adapter's runner
comes from :func:`git_runner`, the one place Git's environment is set and an
observation is told from a named mutation. An inherited variable that names
another Repository, such as ``GIT_DIR``, is removed below it, by
:func:`~dashpot.core.commands.run_command`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .commands import (
    CommandError,
    CommandFailure,
    CommandResult,
    CommandRunner,
    nonzero_exit_fails,
    run_command,
)
from .errors import DashpotError
from .urls import without_credentials


# The RuntimeError base predates the DashpotError contract and stays for
# callers outside the package that catch the built-in type; Dashpot's own
# ``except`` sites name this class.
class GitError(DashpotError, RuntimeError):
    """A Git command that could not answer: non-zero exit, missing binary, or timeout."""

    def __init__(
        self,
        argv: Sequence[str],
        cwd: Path,
        *,
        returncode: int | None = None,
        stderr: str = "",
        detail: str | None = None,
    ) -> None:
        self.argv = tuple(argv)
        self.cwd = cwd
        self.returncode = returncode
        # Git's own words can quote a remote's URL whole, credential included.
        self.stderr = stderr = without_credentials(stderr)
        # ``detail`` is the one-line reason callers put into Diagnostics and
        # refusal messages; the full message keeps the argv for a person.
        self.detail = (
            without_credentials(detail)
            if detail is not None
            else (stderr.strip() or f"exit {returncode}")
        )
        super().__init__(
            without_credentials(f"git {' '.join(self.argv)} failed: {self.detail}")
        )

    @property
    def failure(self) -> CommandFailure | None:
        """Why Git never answered, when its runner said; None for a non-zero exit."""
        cause = self.__cause__
        return cause.code if isinstance(cause, CommandError) else None


# Git's switch for a background reader (git-status(1), "Background
# refresh"). Without it ``git status`` takes ``index.lock`` to write the
# refreshed stat cache back, and an agent's ``git add`` or ``git commit``
# that starts meanwhile fails on the held lock. It turns off only optional
# sub-operations, so a named mutation run under it changes exactly what it did
# before.
_NO_OPTIONAL_LOCKS: Mapping[str, str] = MappingProxyType({"GIT_OPTIONAL_LOCKS": "0"})


# The Git commands Dashpot runs to reach a remote. Over HTTPS each may ask
# ``gh`` for a login, which ``gh`` may first renew (ADR 0224).
_REMOTE_COMMANDS = frozenset({"fetch", "ls-remote", "push"})


# Allows Git no transport (git(1), ``GIT_ALLOW_PROTOCOL``). In a partial clone a
# command that needs an object Git left at the remote would otherwise fetch it,
# and so ask ``gh`` for a login, and be killed at its timeout. This way it fails
# before it reaches the remote. ``GIT_NO_LAZY_FETCH`` is not used: Git releases
# before May 2024 ignore it, and from 2.45 ``git status`` under it takes a
# ``.gitignore`` it cannot read for one that is not there (ADR 0237).
_NO_TRANSPORT: Mapping[str, str] = MappingProxyType({"GIT_ALLOW_PROTOCOL": ""})


# What :meth:`Git.run` adds to the environment of the one command it is running,
# for a runner from :func:`git_runner` to read. A runner takes a command, a
# directory and a timeout, so it travels beside the call.
_own_environment: ContextVar[Mapping[str, str]] = ContextVar(
    "dashpot_git_command_environment", default=MappingProxyType({})
)


def git_runner(
    environment: Mapping[str, str] | None = None,
    *,
    non_interactive: bool = False,
    interruptible: bool = True,
    fetches_missing: bool = False,
) -> CommandRunner:
    """A runner for Git that never takes an optional lock, with ``environment`` added.

    ``GIT_OPTIONAL_LOCKS=0`` overrides both ``environment`` and an inherited
    value, so no observation Dashpot runs competes with a writer for
    ``index.lock``. Any other value in ``environment`` reaches Git, also one of
    :data:`~dashpot.core.commands.REPOSITORY_VARIABLES`, which are removed only
    where they are inherited. What :meth:`Git.run` is given for one command is
    added to ``environment`` for that command alone. ``non_interactive`` and
    ``interruptible`` are :func:`~dashpot.core.commands.run_command`'s: an
    observation stays interruptible, a named mutation opts out and runs to
    completion. A command that reaches a remote is run as one that may renew a
    GitHub login, so it is never killed.

    Under any other command Git itself reaches no remote: in a partial clone,
    one that needs an object Git left there fails rather than fetching it.
    ``fetches_missing`` lets it fetch, for the one mutation that has to:
    creating a Worktree, which checks files out.
    """
    shared = dict(environment or {})

    def run(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        remote = len(args) > 1 and args[1] in _REMOTE_COMMANDS
        settled = {**shared, **_own_environment.get(), **_NO_OPTIONAL_LOCKS}
        if not remote and not fetches_missing:
            settled |= _NO_TRANSPORT
        return run_command(
            args,
            cwd,
            timeout,
            environment=settled,
            non_interactive=non_interactive,
            interruptible=interruptible,
            may_renew_login=remote,
        )

    return run


# The runner of an adapter built without one: interruptible, optional locks off,
# no remote reached.
_OBSERVATION_RUNNER = git_runner()

# The least time a named mutation's adapter gives each Git command (ADR 0014,
# ADR 0019). Dashpot's Git timeout is sized for reads, and a fetch over a slow
# link, a delete push through a pre-push hook, or a Worktree removal deleting
# a large ignored tree can outlast it; a mutation stopped half-way leaves
# partial work behind, which is worse than a long wait.
MUTATION_TIMEOUT = 300.0


def mutation_timeout(timeout: float) -> float:
    """The bound of a named mutation: Dashpot's Git timeout, raised to the floor.

    The floor is :data:`MUTATION_TIMEOUT`; a longer Git timeout still holds.
    """
    return max(timeout, MUTATION_TIMEOUT)


# The limit of each Git command in a command that takes no ``--timeout``, such as
# ``work stop`` or ``integrate --status``. Such a command names it where it
# builds its adapter; one that takes the option passes the option's value.
LOCAL_GIT_TIMEOUT = 5.0


def last_stderr_line(stderr: str) -> str:
    """Take Git's last non-empty stderr line: the reason, after any progress noise.

    The credential of a URL in it is left out.
    """
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return without_credentials(lines[-1]) if lines else ""


@dataclass(frozen=True, slots=True)
class Git:
    """Run ``git`` at one Worktree with one timeout and an injectable runner."""

    root: Path
    timeout: float = LOCAL_GIT_TIMEOUT
    runner: CommandRunner = _OBSERVATION_RUNNER

    def at(self, root: Path, *, timeout: float | None = None) -> Git:
        """Retarget this adapter at another Worktree, keeping its runner."""
        return Git(root, self.timeout if timeout is None else timeout, self.runner)

    def run(
        self, *args: str, environment: Mapping[str, str] | None = None
    ) -> CommandResult:
        """Run git and return the result; a non-zero exit is the caller's to read.

        ``environment`` is added for this command alone, by a runner from
        :func:`git_runner`; an injected runner of another kind never sees it.

        A runner failure — the binary missing, a timeout — is a
        :class:`GitError`; it can never be mistaken for Git answering.
        """
        token = _own_environment.set(environment or {})
        try:
            return self.runner(["git", *args], self.root, self.timeout)
        except (OSError, CommandError) as exc:
            raise GitError(args, self.root, detail=str(exc)) from exc
        finally:
            _own_environment.reset(token)

    def text(self, *args: str) -> str:
        """Stripped stdout of a git command that must succeed."""
        result = self._succeeding(args)
        return result.stdout.strip()

    def maybe(self, *args: str) -> str | None:
        """Stripped stdout, or None only when Git itself answered non-zero.

        This is the "failure is not absence" rule: a missing binary or a
        timeout still raises :class:`GitError` rather than reading as "no".
        """
        result = self.run(*args)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def count(self, *args: str) -> int | None:
        """``maybe`` for a command whose answer is a count, such as rev-list.

        None means Git answered non-zero or with something that is not an
        integer; a runner failure still raises :class:`GitError`.
        """
        answer = self.maybe(*args)
        if answer is None:
            return None
        try:
            return int(answer)
        except ValueError:
            return None

    def records(self, *args: str, fields: Sequence[str]) -> list[tuple[str, ...]]:
        """List refs with ``for-each-ref``, one fixed-arity tuple per ref.

        Fields are ``%00``-separated and each record ends with ``%00`` so a
        value containing a newline — ``%(worktreepath)`` — can never split or
        merge records. The first field must be a refname-shaped one, which
        Git guarantees is newline-free; the record separator is stripped from
        it by arity, never by guessing at the content.
        """
        format_argument = "--format=" + "%00".join(fields) + "%00"
        result = self._succeeding(("for-each-ref", format_argument, *args))
        parts = result.stdout.split("\0")
        width = len(fields)
        listed: list[tuple[str, ...]] = []
        # After every record's closing NUL Git prints its newline separator,
        # which lands at the front of the next record's first field.
        for start in range(0, len(parts) - 1, width):
            record = parts[start : start + width]
            if len(record) < width:
                break
            if start:
                record[0] = record[0].removeprefix("\n")
            listed.append(tuple(record))
        return listed

    def worktree_records(self, *checkouts: Path) -> list[dict[str, str]]:
        """Every record of ``git worktree list``, main working tree first.

        A record maps Git's porcelain keys to their values: ``worktree`` (the
        path), ``HEAD``, ``branch`` (a full refname), and, when present, the
        flag keys ``bare``, ``detached``, ``locked``, and ``prunable`` with
        their reason or an empty string.

        Where Git lists the Git directory first in place of its checkout, the
        record names the checkout if :meth:`main_checkout` finds it, among
        ``checkouts`` where Git does not record it. Only such a Repository
        costs further commands.
        """
        raw = self.text("worktree", "list", "--porcelain", "-z")
        records = _parse_worktree_records(raw)
        if records and records[0].get("worktree") and "bare" not in records[0]:
            records[0]["worktree"] = self.main_checkout(
                records[0]["worktree"], *checkouts
            )
        return records

    def main_checkout(self, listed: str, *checkouts: Path) -> str:
        """The checkout behind a path Git lists as a Worktree, or that path itself.

        Git lists a submodule's Git directory, and one kept apart by
        ``--separate-git-dir``, in place of the checkout. Git is asked which
        checkout the directory belongs to; a failure to ask is a
        :class:`GitError`. A submodule's directory records it. One kept apart
        does not, so its checkout is the first of ``checkouts``, the paths the
        caller knows, whose own Git directory it is and which Git, asked
        there, calls a Worktree.

        The path stays as listed when no checkout is confirmed: a submodule's
        is gone, has moved, or another now stands at its path, or none of
        ``checkouts`` belongs to the directory. A path that is no Git
        directory costs no command
        ([ADR 0233](../../../docs/adr/0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).
        """
        directory = Path(listed)
        if not is_git_directory(directory):
            return listed
        recorded = self.at(directory).maybe("rev-parse", "--show-toplevel")
        if recorded is not None:
            return recorded if is_checkout_of(Path(recorded), directory) else listed
        for checkout in checkouts:
            if not is_checkout_of(checkout, directory):
                continue
            # A submodule moved by hand still points at its Git directory,
            # which records the old path, so Git refuses to run there.
            root = self.at(checkout).maybe("rev-parse", "--show-toplevel")
            if root is not None and Path(root).resolve() == checkout.resolve():
                return root
        return listed

    def records_no_checkout(self, listed: str) -> bool:
        """Whether a path Git lists is a Git directory that records no checkout.

        ``--separate-git-dir`` leaves one. A submodule's records its checkout,
        also when that is gone, until ``git submodule deinit`` unsets it. A bare
        Repository has no checkout to record. Git's list says it is bare, but
        an older Git does not from a linked Worktree where ``core.bare`` is in
        ``config.worktree``, so the directory itself is asked.
        """
        directory = Path(listed)
        if not is_git_directory(directory):
            return False
        asked = self.at(directory).run("config", "--get", "core.worktree")
        # Exit 1 alone means unset. Git fails otherwise, without reading the
        # key, where the checkout it records is gone.
        if asked.returncode != 1:
            return False
        return self.at(directory).maybe("rev-parse", "--is-bare-repository") != "true"

    def _succeeding(self, args: Sequence[str]) -> CommandResult:
        # A non-zero exit here is a failure rather than an answer, so the
        # command's span fails by the error class raised for it.
        with nonzero_exit_fails(GitError):
            result = self.run(*args)
        if result.returncode != 0:
            raise GitError(
                args,
                self.root,
                returncode=result.returncode,
                stderr=result.stderr,
                detail=_missing_git_directory(self.root),
            )
        return result


def is_git_directory(path: Path) -> bool:
    """Whether a path Git lists as a Worktree is a Git directory, by its files alone.

    A checkout may track a file named ``HEAD``, but it has a ``.git`` too.
    """
    return os.path.isfile(path / "HEAD") and not os.path.lexists(path / ".git")


def git_directory(checkout: Path) -> Path | None:
    """The Git directory a checkout's ``.git`` is or points to, read without Git.

    A ``.git`` file that cannot be read, or that names a path which cannot be
    resolved, raises ``OSError`` or ``ValueError``.
    """
    dot_git = checkout / ".git"
    if dot_git.is_dir():
        return dot_git
    if not dot_git.is_file():
        return None
    pointer = dot_git.read_text().strip()
    if not pointer.startswith("gitdir: "):
        return None
    return (checkout / pointer.removeprefix("gitdir: ").strip()).resolve()


def _missing_git_directory(path: Path) -> str | None:
    """Say which Git directory is gone from under the checkout holding ``path``.

    So it is in a linked Worktree whose main checkout was moved or deleted. Git
    2.55 names no path there: ``not a git repository: (null)``.
    """
    try:
        for checkout in (path, *path.parents):
            if (checkout / ".git").exists():
                own = git_directory(checkout)
                if own is None or own.exists():
                    return None
                return f"{checkout / '.git'} names a Git directory that is gone: {own}"
    except (OSError, ValueError):
        pass
    return None


def is_checkout_of(checkout: Path, directory: Path) -> bool:
    """Whether the checkout's own Git directory is ``directory``.

    A linked Worktree's is private to it, so it is no checkout of the
    Repository's shared one.
    """
    try:
        own = git_directory(checkout)
        return own is not None and own.resolve() == directory.resolve()
    except (OSError, ValueError):
        return False


def _parse_worktree_records(raw: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for field in raw.split("\0"):
        if not field:
            if current:
                records.append(current)
                current = {}
            continue
        key, separator, value = field.partition(" ")
        current[key] = value if separator else ""
    if current:
        records.append(current)
    return records

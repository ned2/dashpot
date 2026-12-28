"""Run provisioning queries inside the operator's Codex sandbox.

This script uses only the standard library so an isolated Python can run it
without importing Dashpot or writing bytecode. Only boolean results leave
the sandbox; command output and environment values never do.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn
from urllib.parse import urlsplit

# How long before a login expires ``gh`` renews it on its next use
# (``refreshExpiryLeeway`` in the source of 2.108.0).
_RENEWAL_LEEWAY = 10 * 60
# How ``gh`` words GitHub's refusal of a stored login and of a token from the
# environment, in that order.
_REJECTED = ("HTTP 401", "status code: 401")


def _stop(process: subprocess.Popen[str]) -> None:
    """Stop a timed-out group while its unreaped leader still holds the group ID."""
    if process.returncode is not None:
        return
    try:
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
            break
        time.sleep(0.01)
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _run(args: list[str], timeout: float, *, capture: bool = False) -> tuple[int, str]:
    """Run a bounded, non-interactive probe, discarding unneeded output."""
    try:
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
            env={
                **os.environ,
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_TERMINAL_PROMPT": "0",
                "GCM_INTERACTIVE": "Never",
                "SSH_ASKPASS_REQUIRE": "never",
            },
        ) as process:
            try:
                stdout, _stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                return -1, ""
            finally:
                _stop(process)
            code = process.returncode
            assert isinstance(code, int)
            return code, (stdout or "").strip() if capture else ""
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _writable(path: str, timeout: float) -> bool:
    """Check a directory's effective sandbox grant without creating a file."""
    return Path(path).is_dir() and _run(["test", "-w", path], timeout)[0] == 0


def _cache(name: str, timeout: float) -> bool:
    """Whether the named cache variable selects an absolute, writable directory."""
    value = os.environ.get(name, "")
    return bool(value) and Path(value).is_absolute() and _writable(value, timeout)


def _ssh_destination(url: str) -> tuple[str, int | None] | None:
    """The SSH destination of a Git remote, or none for another transport."""
    if url.startswith(("ssh://", "git+ssh://")):
        parsed = urlsplit(url)
        if not parsed.hostname:
            raise ValueError("missing SSH host")
        user = f"{parsed.username}@" if parsed.username else ""
        return f"{user}{parsed.hostname}", parsed.port
    if "://" in url:
        return None
    scp = re.match(r"^(?!/)([^/:]+@[^/:]+|[^/:]+):.+", url)
    return (str(scp.group(1)), None) if scp else None


def _ssh(url: str, timeout: float) -> bool | None:
    """Check the profile's effective OpenSSH configuration for an SSH remote."""
    try:
        destination = _ssh_destination(url)
        if destination is None:
            return None
        command = os.environ.get("GIT_SSH_COMMAND")
        if not command:
            code, command = _run(
                ["git", "config", "--get", "core.sshCommand"], timeout, capture=True
            )
            if code not in {0, 1}:
                return False
        args = ["-G", "-o", "BatchMode=yes"]
        host, port = destination
        if port is not None:
            args += ["-p", str(port)]
        args.append(host)
        if command:
            # Git evaluates these operator-owned command strings with a shell.
            invocation = ["/bin/sh", "-c", command + ' "$@"', "ssh-preflight", *args]
        else:
            invocation = [os.environ.get("GIT_SSH", "ssh"), *args]
        return _run(invocation, timeout)[0] == 0
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class _Login:
    """What ``gh`` says of the logins it would use."""

    # None where ``gh`` cannot tell without renewing the login.
    works: bool | None
    # Whether a ``gh`` that Git starts for the login may renew one.
    renewal_due: bool


def _renewal_due(account: dict[str, Any], horizon: float) -> bool:
    """Whether ``gh`` would renew this account's login on a use before ``horizon``."""
    expiry = account.get("tokenExpiresAt")
    return bool(account.get("refreshable")) and (
        expiry is None or datetime.fromisoformat(expiry).timestamp() <= horizon
    )


def _account_works(account: dict[str, Any], renewal_due: bool) -> bool | None:
    """Whether one account's login works, or none where ``gh`` could not tell."""
    if account["state"] == "success":
        return True
    # Any other error, such as an unreachable network, says nothing of the login.
    if not any(refusal in account.get("error", "") for refusal in _REJECTED):
        return None
    if not renewal_due:
        return False
    # Refused as it stands, but the next ``gh`` command may renew it.
    expiry = account.get("refreshTokenExpiresAt")
    expired = expiry is not None and datetime.fromisoformat(expiry) <= datetime.now(UTC)
    return False if expired else None


def _login(timeout: float) -> _Login:
    """Check the active ``gh`` logins without renewing one.

    A renewal replaces the stored login, so stopping ``gh`` during one can
    lose it, and every command here can be stopped. ``--no-refresh`` came
    with renewal itself, in 2.103.0, so a ``gh`` whose help does not name it
    never renews. ``--json`` came in 2.81.0; an older ``gh`` refuses it, which
    is no answer. The JSON names accounts, but never a token unless asked to:
    only each account's state, refusal and expiry are read.
    """
    if shutil.which("gh") is None:
        # Git may still start one: ``gh auth setup-git`` names it by its path.
        return _Login(works=False, renewal_due=True)
    status = ["gh", "auth", "status"]
    code, usage = _run([*status, "--help"], timeout, capture=True)
    if code != 0:
        return _Login(works=None, renewal_due=True)
    renews = "--no-refresh" in usage
    if renews:
        status.append("--no-refresh")
    # ``gh`` uses only a host's active account, so no other is asked about.
    code, answer = _run([*status, "--active", "--json", "hosts"], timeout, capture=True)
    if code != 0:
        return _Login(works=None, renewal_due=renews)
    try:
        accounts = [
            account for host in json.loads(answer)["hosts"].values() for account in host
        ]
        # Git may ask for the login at any point of its own timeout.
        horizon = time.time() + _RENEWAL_LEEWAY + timeout
        due = [renews and _renewal_due(account, horizon) for account in accounts]
        works = [
            _account_works(account, renewal)
            for account, renewal in zip(accounts, due, strict=True)
        ]
    except (AttributeError, LookupError, RecursionError, TypeError, ValueError):
        return _Login(works=None, renewal_due=renews)
    if not works or False in works:
        return _Login(works=False, renewal_due=any(due))
    return _Login(works=None if None in works else True, renewal_due=any(due))


def _may_ask_gh(url: str, timeout: float) -> bool:
    """Whether ``git ls-remote`` may ask ``gh`` for a login to reach this URL.

    ``gh`` answers Git for HTTPS alone, which an HTTP remote can redirect to.
    Git rewrites the URL by its ``insteadOf`` settings once more, so a push
    URL over SSH can still be read over HTTPS.
    """
    code, used = _run(
        ["git", "ls-remote", "--get-url", "--", url], timeout, capture=True
    )
    return code != 0 or not used or re.search(r"https?:", used, re.I) is not None


def probe(
    root: str, git_directory: str, remote: str, timeout: float
) -> dict[str, bool | None]:
    """Collect every applicable check without retaining command output."""
    code, url = _run(
        ["git", "remote", "get-url", "--push", remote], timeout, capture=True
    )
    remote_exists = code == 0 and bool(url)
    ssh = _ssh(url, timeout) if remote_exists else None
    login = _login(timeout)
    git_remote = None
    # A ``gh`` that Git asks for the login has no option not to renew it. This
    # runs next, while what is known of the login is fresh.
    if remote_exists and not (login.renewal_due and _may_ask_gh(url, timeout)):
        git_remote = _run(["git", "ls-remote", "--", url], timeout)[0] == 0
    return {
        "worktreeRoot": _writable(root, timeout),
        "gitDirectory": _writable(git_directory, timeout),
        "uvCache": _cache("UV_CACHE_DIR", timeout),
        "preCommitCache": _cache("PRE_COMMIT_HOME", timeout),
        "remote": remote_exists,
        "ssh": ssh,
        "gitRemote": git_remote,
        "authentication": login.works,
        "loginRenewalDue": login.renewal_due,
    }


def _interrupt(signum: int, _frame: FrameType | None) -> NoReturn:
    """Unwind an active probe so its child group is stopped before exit."""
    raise SystemExit(128 + signum)


def main() -> None:
    """Print boolean observations for the parent preflight to validate."""
    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)
    root, git_directory, remote, timeout = sys.argv[1:]
    print(json.dumps(probe(root, git_directory, remote, float(timeout))))


if __name__ == "__main__":
    main()

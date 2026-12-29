"""Measure whether a Git command Dashpot stops can lose a ``gh`` login (#863).

Two parts, written as one JSONL trace:

- ``login``: real ``gh`` binaries renew a made-up login against a stand-in
  GitHub that takes seconds to answer, while Dashpot's own code stops the Git
  command that started ``gh``. Run for Dashpot at ``--before`` and as it stands.
- ``answer``: what Dashpot's reads say in partial clones that may not fetch,
  beside what they say in a full clone, for each Git given.

Everything runs under bubblewrap, with no network but loopback, no session bus,
and the user's home and runtime directories hidden, so neither the real login
nor github.com can be reached.

    uv run python scripts/experiments/git-863/run.py --root <empty directory> \\
        --out <trace.jsonl> --before <commit> --gh <gh> ... --git <git> ...
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from typing import Any, override

HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parents[2]
HOST = "github.localhost"
# The command's own limit, and how long the stand-in takes to answer a renewal:
# past the limit and the two seconds a stopped command is given to end.
TIMEOUT = 2.0
ANSWER_AFTER = 7.0
SOURCES = (
    "src/dashpot/core/commands.py",
    "src/dashpot/core/git.py",
    "src/dashpot/repository/cleanup/obstacles.py",
    "src/dashpot/repository/cleanup/perform.py",
    "src/dashpot/repository/observe.py",
    "src/dashpot/repository/worktrees/create.py",
)
LOGIN_CASES = (
    "observation-timeout",
    "observation-exit",
    "observation-ctrl-c",
    "preview-timeout",
    "preview-exit",
    "removal-timeout",
    "create-timeout",
    "create-ctrl-c",
    "create-hook-timeout",
    "create-filter-timeout",
)
BRANCHES = ("landed", "clean", "conflict", "untouched")


def git(cwd: Path, *args: str) -> str:
    """The output of a Git command that must succeed."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"git {' '.join(args)}: {done.stderr}")
    return done.stdout


# --- The fixture -------------------------------------------------------------


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def commit(root: Path, message: str) -> None:
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "-m", message)


def make_origin(origin: Path) -> None:
    """A Dashpot Project with Branches that landed, did not, and conflict."""
    lines = "".join(f"line {number}\n" for number in range(40))
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    write(
        origin,
        ".dashpot/config.json",
        json.dumps(
            {
                "projectId": "project:fixture",
                "displayLabel": "Fixture",
                "repositoryId": "repository:fixture",
                "issueSource": {"kind": "markdown", "path": "issues"},
            }
        ),
    )
    metadata = {
        "id": "I_35",
        "number": 35,
        "reference": "thirty-five",
        "state": "open",
        "stateReason": None,
        "labels": [],
        "assignees": [],
        "author": "fixture",
        "relationships": {
            "parent": None,
            "subIssues": [],
            "blockedBy": [],
            "blocking": [],
        },
        "issueType": None,
        "milestone": None,
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-01T00:00:00Z",
        "closedAt": None,
    }
    issue = f"---\n{json.dumps(metadata)}\n---\n# Thirty five\n\nBody.\n"
    write(origin, "issues/thirty-five.md", issue)
    write(origin, "a.txt", lines)
    write(origin, "dir/f", "f\n")
    # A nested rule un-ignores a file the top one ignores.
    write(origin, ".gitignore", "*.log\n.dashpot/state/\n")
    write(origin, "dir/.gitignore", "!keep.log\n")
    commit(origin, "first")

    def branch(name: str, changes: dict[str, str]) -> None:
        git(origin, "switch", "-q", "-c", name, "main")
        for path, text in changes.items():
            write(origin, path, text)
        commit(origin, name)
        git(origin, "switch", "-q", "main")

    branch("landed", {"a.txt": lines.replace("line 3\n", "line 3 landed\n")})
    branch("clean", {"a.txt": lines.replace("line 35\n", "line 35 mine\n")})
    branch("conflict", {"a.txt": lines.replace("line 10\n", "line 10 theirs\n")})
    branch("untouched", {"new.txt": "new\n"})
    git(origin, "merge", "-q", "--squash", "landed")
    commit(origin, "land it")
    ours = (origin / "a.txt").read_text().replace("line 10\n", "line 10 ours\n")
    write(origin, "a.txt", ours)
    commit(origin, "main goes on")


def make_clones(root: Path, origin: Path) -> None:
    """A full clone and a partial one, each checked out before ``main`` went on."""
    for name, options in (("full", ()), ("partial", ("--filter=blob:none",))):
        clone, linked = root / name, root / f"{name}-linked"
        source = f"file://{origin}"
        git(root, "clone", "-q", "--no-checkout", *options, source, str(clone))
        git(clone, "checkout", "-q", "-B", "main", "origin/main~2")
        # A Worktree whose status has to read a file only the remote holds: a
        # staged rename against a commit that was never checked out.
        git(clone, "worktree", "add", "-q", "-b", "gone", str(linked))
        git(linked, "mv", "a.txt", "b.txt")
        git(linked, "reset", "-q", "--soft", "origin/clean")
        git(clone, "remote", "set-url", "origin", f"https://{HOST}/fixture/repo.git")


# --- The stand-in for GitHub -------------------------------------------------


class Standin:
    """A proxy on loopback that plays GitHub: it renews once, slowly."""

    def __init__(self, directory: Path, certificate: Path) -> None:
        self.spent = 0
        self.connections = 0
        self.answered = threading.Event()
        self.refresh_token = "ghr_fixture_old"
        self.marker = directory / "spent"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        standin = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            @override
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_CONNECT(self) -> None:
                standin.connections += 1
                self.send_response(200)
                self.end_headers()
                try:
                    self.request = context.wrap_socket(self.request, server_side=True)
                except OSError:
                    self.close_connection = True
                    return
                # Reads and answers over TLS from here on.
                self.setup()
                self.close_connection = False

            def do_GET(self) -> None:
                # Git over HTTPS: no answer without a login, and nothing with one.
                known = "Authorization" in self.headers
                self.reply(404 if known else 401, b"", "text/plain")

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not self.path.endswith("/login/oauth/access_token"):
                    self.reply(404, b"", "text/plain")
                    return
                asked = urllib.parse.parse_qs(body.decode())["refresh_token"][0]
                if asked != standin.refresh_token:
                    refused = json.dumps({"error": "bad_refresh_token"}).encode()
                    self.reply(200, refused, "application/json")
                    return
                standin.spent += 1
                standin.refresh_token = "ghr_fixture_new"
                standin.marker.touch()
                time.sleep(ANSWER_AFTER)
                answer = {
                    "access_token": "ghu_fixture_new",
                    "token_type": "bearer",
                    "scope": "repo",
                    "expires_in": 28800,
                    "refresh_token": "ghr_fixture_new",
                    "refresh_token_expires_in": 15897600,
                }
                self.reply(200, json.dumps(answer).encode(), "application/json")
                standin.answered.set()

            def reply(self, status: int, body: bytes, kind: str) -> None:
                # Whoever asked may have been stopped meanwhile.
                with suppress(OSError):
                    self.send_response(status)
                    if status == 401:
                        self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"


def write_login(directory: Path) -> Path:
    """A made-up login, expired, in the file ``gh`` keeps where it has no keyring."""
    config = directory / "gh"
    config.mkdir()
    token = {
        "access_token": "ghu_fixture_old",
        "refresh_token": "ghr_fixture_old",
        "expires_in": '"28800"',
        "expires_at": '"2026-01-01T00:00:00Z"',
        "refresh_token_expires_in": '"15897600"',
        "refresh_token_expires_at": '"2036-01-01T00:00:00Z"',
    }

    def block(indent: int) -> str:
        return "".join(f"{' ' * indent}{key}: {token[key]}\n" for key in token)

    (config / "hosts.yml").write_text(
        f"{HOST}:\n    git_protocol: https\n    user: fixture\n"
        f"    refreshable_oauth_token:\n{block(8)}"
        f"    users:\n        fixture:\n            refreshable_oauth_token:\n{block(16)}"
    )
    (config / "config.yml").write_text('version: "1"\ntelemetry: disabled\n')
    return config / "hosts.yml"


# --- The login part ----------------------------------------------------------


def processes_of(directory: Path) -> list[int]:
    """The other processes whose environment names ``directory``."""
    needle = f"{directory}/".encode()
    found: list[int] = []
    for entry in Path("/proc").glob("[0-9]*"):
        with suppress(OSError):
            if needle in (entry / "environ").read_bytes():
                found.append(int(entry.name))
    return found


def measure_login(
    root: Path, gh: Path, source: tuple[str, Path], case: str
) -> dict[str, Any]:
    """Stop one command in the middle of a renewal and see which login is stored."""
    label, tree = source
    version = subprocess.run([gh, "--version"], capture_output=True, text=True)
    release = version.stdout.split()[2]
    directory = root / "cases" / f"{label}-{release}-{case}"
    directory.mkdir(parents=True)
    kind = "full" if case.startswith(("create-hook", "create-filter")) else "partial"
    repository, linked = directory / "repo", directory / "linked"
    shutil.copytree(root / kind, repository, symlinks=True)
    shutil.copytree(root / f"{kind}-linked", linked, symlinks=True)
    git(repository, "worktree", "repair", str(linked))
    binaries = directory / "bin"
    binaries.mkdir()
    (binaries / "gh").symlink_to(gh)
    standin = Standin(directory, root / "certificate.pem")
    hosts = write_login(directory)
    environment = {
        **os.environ,
        "PATH": f"{binaries}:{os.environ['PATH']}",
        "PYTHONPATH": str(tree),
        "GH_CONFIG_DIR": str(hosts.parent),
        "XDG_STATE_HOME": str(directory / "state"),
        "XDG_CONFIG_HOME": str(directory / "config"),
        "HTTP_PROXY": standin.url,
        "HTTPS_PROXY": standin.url,
        "https_proxy": standin.url,
        "GH_NO_UPDATE_NOTIFIER": "1",
        "GH_TELEMETRY": "0",
        "DASHPOT_EVENT_LEVEL": "off",
    }
    started = time.monotonic()
    probe = subprocess.Popen(
        [sys.executable, __file__, "--probe", case, "--root", str(directory)],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    if case.endswith("ctrl-c"):
        while not standin.marker.exists() and probe.poll() is None:
            time.sleep(0.02)
        if standin.marker.exists():
            # As a terminal does: every process of the foreground group.
            os.killpg(probe.pid, signal.SIGINT)
    out, err = probe.communicate(timeout=60)
    returned = time.monotonic() - started
    deadline = time.monotonic() + 30
    while processes_of(directory) and time.monotonic() < deadline:
        time.sleep(0.1)
    if standin.spent:
        standin.answered.wait(30)
    stored = hosts.read_text()
    standin.server.shutdown()
    if not out.strip():
        raise SystemExit(f"{directory.name} said nothing: {err}")
    return {
        "kind": "login",
        "dashpot": label,
        "gh": release,
        "case": case,
        "remoteReached": standin.connections > 0,
        "renewals": standin.spent,
        "stored": "new" if "ghr_fixture_new" in stored else "old",
        "secondsUntilReturned": round(returned, 1),
        "processesLeft": len(processes_of(directory)),
        **json.loads(out),
    }


def probe(case: str, directory: Path) -> None:
    """Run one case through the Dashpot on ``PYTHONPATH``, and print what it said."""
    from dashpot.core import git as git_module
    from dashpot.core.commands import RunningCommands
    from dashpot.core.git import Git
    from dashpot.repository.cleanup.perform import cleanup_git
    from dashpot.repository.cleanup.targets import WorktreeCleanupRequest
    from dashpot.repository.observe import assess_content_integration
    from dashpot.repository.worktrees.create import create_issue_worktree

    by_hand = case.endswith(("exit", "ctrl-c"))
    # Where the case stops the command itself, its own limit must not come first.
    limit = 60.0 if by_hand else TIMEOUT
    # A named mutation's limit is otherwise at least five minutes.
    git_module.MUTATION_TIMEOUT = limit
    repository, linked = directory / "repo", directory / "linked"
    request = WorktreeCleanupRequest(repository, linked)

    def read(adapter: Git) -> object:
        return assess_content_integration(adapter, "origin/main", "origin/clean", None)

    def create() -> object:
        plan = create_issue_worktree(
            repository,
            "35",
            branch="made",
            worktree_root_option=directory / "pool",
            timeout=limit,
            environ={},
        )
        return "created" if plan.created else list(plan.refusals)

    def remove() -> object:
        git = cleanup_git(request, limit)
        done = git.run("worktree", "remove", "--", str(linked))
        return [done.returncode, done.stderr.strip()]

    if case.startswith("create-hook"):
        hook = repository / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexec git ls-remote origin\n")
        hook.chmod(0o755)
    if case.startswith("create-filter"):
        write(repository, ".git/info/attributes", "a.txt filter=remote\n")
        git(repository, "config", "filter.remote.smudge", "git ls-remote origin; cat")
    actions: dict[str, Callable[[], object]] = {
        "observation": lambda: read(Git(repository, limit)),
        "preview": lambda: read(cleanup_git(request, limit, preview=True)),
        "removal": remove,
        "create": create,
    }
    if case.endswith("exit"):
        # As in the dashboard: a pool's thread reads, and the exit interrupts it.
        running = RunningCommands()
        running.adopt()

        def leave() -> None:
            deadline = time.monotonic() + 10
            while not (directory / "spent").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            running.interrupt()

        threading.Thread(target=leave, daemon=True).start()
    try:
        said: dict[str, object] = {"answer": actions[case.split("-")[0]]()}
    except (Exception, KeyboardInterrupt) as exc:
        said = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(said))


# --- The answer part ---------------------------------------------------------


def read_answers(directory: Path, clone: str, manner: str) -> None:
    """Print what Dashpot's reads say in ``clone``, run the ``manner`` way."""
    from dashpot.core.commands import CommandResult, run_command
    from dashpot.core.git import Git, GitError, git_runner
    from dashpot.repository.cleanup.obstacles import ignored_content
    from dashpot.repository.observe import assess_content_integration

    def without_lazy_fetch(
        args: Sequence[str], cwd: Path, timeout: float
    ) -> CommandResult:
        return run_command(args, cwd, timeout, environment={"GIT_NO_LAZY_FETCH": "1"})

    runner = without_lazy_fetch if manner == "GIT_NO_LAZY_FETCH" else git_runner()
    repository, linked = directory / clone, directory / f"{clone}-linked"
    sparse = directory / f"{clone}-sparse"
    adapter = Git(repository, 30, runner)
    answers: dict[str, object] = {}

    def answer(name: str, asked: Callable[[], object]) -> None:
        try:
            said = asked()
        except GitError:
            said = None
        answers[name] = "unknown" if said is None else said

    def status(path: Path) -> object:
        done = adapter.at(path).run(
            "status", "--porcelain=v1", "--untracked-files=normal"
        )
        return None if done.returncode else sorted(done.stdout.splitlines())

    def ignored() -> object:
        paths, blockers = ignored_content(adapter, sparse)
        return None if blockers else sorted(paths)

    for name in BRANCHES:
        ref = f"origin/{name}"
        answer(
            f"content of {name}",
            lambda ref=ref: assess_content_integration(
                adapter, "origin/main", ref, None
            ),
        )
        answer(
            f"commits of {name}",
            lambda ref=ref: adapter.count("rev-list", "--count", f"origin/main..{ref}"),
        )
    answer("status", lambda: status(repository))
    answer("status with a staged rename", lambda: status(linked))
    answer("status of a sparse checkout", lambda: status(sparse))
    answer("ignored in a sparse checkout", ignored)
    print(json.dumps(answers))


def measure_answers(root: Path, binary: Path, tree: Path) -> Iterator[dict[str, Any]]:
    """Dashpot's reads under one Git: in a full clone, and in partial ones."""
    path = f"{binary.parent}:{os.environ['PATH']}"
    environment = {**os.environ, "PATH": path, "PYTHONPATH": str(tree)}
    done = subprocess.run([binary, "--version"], capture_output=True, text=True)
    version = done.stdout.split()[2]
    directory = root / f"answers-{version}"
    directory.mkdir()

    def run(cwd: Path, *args: str) -> str:
        finished = subprocess.run(
            args, cwd=cwd, env=environment, capture_output=True, text=True
        )
        if finished.returncode:
            raise SystemExit(f"{' '.join(args)}: {finished.stderr}")
        return finished.stdout

    def missing(*clones: Path) -> int:
        listing = ("git", "rev-list", "--objects", "--all", "--missing=print")
        return sum(
            line.startswith("?")
            for clone in clones
            for line in run(clone, *listing).splitlines()
        )

    remote = f"file://{root / 'origin'}"
    for clone, options in (
        ("full", ()),
        ("blobless", ("--filter=blob:none",)),
        ("treeless", ("--filter=tree:0",)),
    ):
        at, linked = directory / clone, directory / f"{clone}-linked"
        sparse = directory / f"{clone}-sparse"
        run(directory, "git", "clone", "-q", *options, remote, clone)
        run(at, "git", "worktree", "add", "-q", "-b", "linked", str(linked))
        run(linked, "git", "mv", "a.txt", "b.txt")
        run(linked, "git", "reset", "-q", "--soft", "origin/clean")
        run(directory, "git", "clone", "-q", "--sparse", *options, remote, sparse.name)
        write(sparse, "dir/keep.log", "mine\n")
        # Dashpot first: an old Git ignores the variable, and fetches.
        for manner in ("dashpot", "GIT_NO_LAZY_FETCH"):
            before = missing(at, sparse)
            asked = run(
                directory,
                *(sys.executable, __file__, "--answers", clone, manner),
                *("--root", str(directory)),
            )
            yield {
                "kind": "answer",
                "git": version,
                "clone": clone,
                "manner": manner,
                "missingBefore": before,
                "missingAfter": missing(at, sparse),
                "answers": json.loads(asked),
            }


# --- The runner --------------------------------------------------------------


def enter_sandbox(options: argparse.Namespace) -> int:
    """Run this file again where neither the network nor the user's home is."""
    root = options.root.resolve()
    if any(root.iterdir()):
        raise SystemExit(f"{root} is not empty")
    before = root / "before"
    before.mkdir()
    archive = subprocess.run(
        ["git", "archive", options.before, "src"],
        cwd=CHECKOUT,
        capture_output=True,
        check=True,
    )
    with tarfile.open(fileobj=BytesIO(archive.stdout)) as packed:
        packed.extractall(before, filter="data")
    home = root / "home"
    home.mkdir()
    ghs = [path.resolve() for path in options.gh]
    # Not resolved, since a Git finds its own programs from its prefix.
    gits = [path.absolute() for path in options.git]
    # The checkout holds its virtual environment, whose interpreter is elsewhere,
    # behind a link.
    python = Path(sys.executable).readlink().parent.parent
    shown = [CHECKOUT, python, python.resolve(), *ghs]
    shown += [path.parent.parent for path in gits if path.parts[1] != "usr"]
    command = [
        *("bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"),
        *("--tmpfs", "/home", "--tmpfs", "/run", "--tmpfs", "/tmp"),
        *(part for path in shown for part in ("--ro-bind", str(path), str(path))),
        *("--bind", str(root), str(root), "--chdir", str(root)),
        *("--unshare-net", "--unshare-pid", "--die-with-parent", "--clearenv"),
        *("--setenv", "HOME", str(home), "--setenv", "PATH", "/usr/bin:/bin"),
        *("--setenv", "LC_ALL", "C.UTF-8", "--setenv", "GIT_CONFIG_NOSYSTEM", "1"),
        *("--setenv", "GIT_SSL_NO_VERIFY", "1"),
        *("--setenv", "PYTHONDONTWRITEBYTECODE", "1"),
        *(sys.executable, str(Path(__file__).resolve()), "--inside"),
        *("--root", str(root)),
        *("--before", git(CHECKOUT, "rev-parse", options.before).strip()),
        *(part for path in ghs for part in ("--gh", str(path))),
        *(part for path in gits for part in ("--git", str(path))),
    ]
    status = subprocess.run(command).returncode
    if status == 0:
        shutil.copyfile(root / "trace.jsonl", options.out)
    return status


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(options: argparse.Namespace) -> None:
    """Build the fixture, run every case, and write the trace."""
    root = options.root
    write(
        root,
        "home/.gitconfig",
        "[user]\n\tname = Fixture\n\temail = fixture@example.com\n"
        "[uploadpack]\n\tallowFilter = true\n\tallowAnySHA1InWant = true\n"
        "[advice]\n\tdetachedHead = false\n"
        f'[credential "https://{HOST}"]\n\thelper = !gh auth git-credential\n',
    )
    make_origin(root / "origin")
    make_clones(root, root / "origin")
    key, certificate = root / "key.pem", root / "certificate.pem"
    subprocess.run(
        [
            *("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes"),
            *("-days", "2", "-subj", f"/CN={HOST}"),
            *("-keyout", str(key), "-out", str(certificate)),
        ],
        check=True,
        capture_output=True,
    )
    certificate.write_text(key.read_text() + certificate.read_text())
    records: list[dict[str, Any]] = [
        {
            "kind": "environment",
            "platform": sys.platform,
            "git": git(root, "--version").split()[2],
            "head": options.before,
            "timeoutSeconds": TIMEOUT,
            "answerAfterSeconds": ANSWER_AFTER,
            "experimentSHA256": {
                name: sha256(HERE / name) for name in ("run.py", "verify.mjs")
            },
            "sourceSHA256": {name: sha256(CHECKOUT / name) for name in SOURCES},
        }
    ]
    after = CHECKOUT / "src"
    asked = [
        (gh, source, case)
        for source in (("before", root / "before" / "src"), ("after", after))
        for gh in options.gh
        for case in LOGIN_CASES
    ]
    with ThreadPoolExecutor(3) as pool:
        records += pool.map(lambda one: measure_login(root, *one), asked)
    for binary in options.git:
        records += measure_answers(root, binary, after)
    text = "".join(json.dumps(record) + "\n" for record in records)
    (root / "trace.jsonl").write_text(text.replace(str(root), "$ROOT"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--before")
    parser.add_argument("--gh", type=Path, action="append", default=[])
    parser.add_argument("--git", type=Path, action="append", default=[])
    parser.add_argument("--inside", action="store_true")
    parser.add_argument("--probe")
    parser.add_argument("--answers", nargs=2)
    options = parser.parse_args()
    if options.probe:
        probe(options.probe, options.root)
    elif options.answers:
        read_answers(options.root, *options.answers)
    elif options.inside:
        measure(options)
    else:
        return enter_sandbox(options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

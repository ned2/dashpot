from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import pytest

from factories import git, init_repository, use_made_up_signatures

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# The maintenance script is intentionally not part of the installed package.
sys.path.insert(0, str(PROJECT_ROOT))
from scripts import check_quality  # ruff: ignore[module-import-not-at-top-of-file]

sys.path.pop(0)


@dataclass(frozen=True, slots=True)
class Gate:
    """One gate the quality script ran, with the directory and environment it got."""

    name: str
    command: list[str]
    cwd: Path
    env: Mapping[str, str] | None


def record_gates(
    monkeypatch: pytest.MonkeyPatch, *, failing: str | None = None
) -> list[Gate]:
    """Replace every gate with a recorder, raising for the gate named ``failing``."""
    calls: list[Gate] = []

    def run_gate(
        name: str,
        command: list[str],
        *,
        cwd: Path = check_quality.PROJECT_ROOT,
        env: Mapping[str, str] | None = None,
    ) -> None:
        calls.append(Gate(name, command, cwd, env))
        if name == failing:
            raise subprocess.CalledProcessError(1, command)
        if name == "Build distributions":
            distributions = Path(command[-1])
            distributions.mkdir()
            (distributions / "dashpot.whl").touch()
            (distributions / "dashpot.tar.gz").touch()

    monkeypatch.setattr(check_quality, "run_gate", run_gate)
    return calls


def test_direct_quality_gate_includes_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = record_gates(monkeypatch)

    check_quality.run_quality_gates()

    assert "Tests" in [gate.name for gate in calls]


def test_pre_push_quality_gate_skips_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = record_gates(monkeypatch)

    check_quality.run_quality_gates(include_tests=False)

    assert "Tests" not in [gate.name for gate in calls]


def test_skip_tests_option_configures_quality_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_selections: list[bool] = []
    monkeypatch.delenv(check_quality.PRE_COMMIT_TO_REF, raising=False)
    monkeypatch.setattr(
        check_quality,
        "run_quality_gates",
        lambda *, include_tests=True: test_selections.append(include_tests),
    )

    assert check_quality.main(["--skip-tests"]) == 0
    assert test_selections == [False]


def test_pre_push_forwards_test_skip_to_pushed_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = record_gates(monkeypatch)

    check_quality.run_pushed_revision("abc123", include_tests=False)

    pushed_gate = next(
        gate for gate in calls if gate.name == "Quality gates for pushed revision"
    )
    assert pushed_gate.command[-1] == "--skip-tests"


def test_pushed_revision_gate_runs_in_its_checkout_without_the_hook_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Git exports these to a pre-push hook run from a linked Worktree.
    monkeypatch.setenv("GIT_DIR", "/hook/worktree/.git")
    monkeypatch.setenv("GIT_INDEX_FILE", "/hook/worktree/.git/index")
    monkeypatch.setenv(check_quality.PRE_COMMIT_TO_REF, "abc123")
    monkeypatch.setenv(check_quality.PRE_COMMIT_LOCAL_BRANCH, "refs/heads/topic")
    monkeypatch.setenv("DASHPOT_QUALITY_KEPT", "kept")
    calls = record_gates(monkeypatch)

    check_quality.run_pushed_revision("abc123")

    paths, signatures, checkout, pushed, removal = calls
    assert paths.name == "Local paths in the commits being pushed"
    assert signatures.name == "Signatures of the commits being pushed"
    for commits in (paths, signatures):
        assert commits.command[-2:] == ["--pushed", "abc123"]
        assert commits.cwd == check_quality.PROJECT_ROOT
    assert checkout.name == "Checkout pushed revision"
    assert checkout.command[-1] == "abc123"
    assert pushed.name == "Quality gates for pushed revision"
    assert pushed.cwd == Path(checkout.command[-2])
    assert pushed.env is not None
    assert pushed.env["DASHPOT_QUALITY_KEPT"] == "kept"
    assert not [
        name
        for name in pushed.env
        if name.startswith("GIT_")
        or name
        in (check_quality.PRE_COMMIT_TO_REF, check_quality.PRE_COMMIT_LOCAL_BRANCH)
    ]
    assert removal.name == "Remove pushed revision worktree"
    assert removal.command[-1] == checkout.command[-2]


def test_a_failed_pushed_revision_gate_still_removes_its_worktree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = record_gates(monkeypatch, failing="Quality gates for pushed revision")

    with pytest.raises(subprocess.CalledProcessError):
        check_quality.run_pushed_revision("abc123")

    _paths, _signatures, checkout, _pushed, removal = calls
    assert removal.name == "Remove pushed revision worktree"
    assert removal.command == [
        "git",
        "worktree",
        "remove",
        "--force",
        checkout.command[-2],
    ]


def test_a_failed_checkout_removes_no_worktree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = record_gates(monkeypatch, failing="Checkout pushed revision")

    with pytest.raises(subprocess.CalledProcessError):
        check_quality.run_pushed_revision("abc123")

    assert [gate.name for gate in calls][2:] == ["Checkout pushed revision"]


@pytest.mark.parametrize(
    "failing",
    [
        "Local paths in the commits being pushed",
        "Signatures of the commits being pushed",
    ],
)
def test_a_refused_commit_stops_the_push_before_its_checkout(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    calls = record_gates(monkeypatch, failing=failing)

    with pytest.raises(subprocess.CalledProcessError):
        check_quality.run_pushed_revision("abc123")

    assert calls[-1].name == failing
    assert "Checkout pushed revision" not in [gate.name for gate in calls]


def test_only_the_tracked_hooks_directory_is_a_configured_hooks_path() -> None:
    for spelling in (".githooks", ".githooks/", "./.githooks"):
        assert check_quality.hooks_path_warning(spelling) is None

    unset = check_quality.hooks_path_warning(None)
    elsewhere = check_quality.hooks_path_warning("/elsewhere/hooks")

    assert unset is not None
    assert "core.hooksPath is unset" in unset
    assert "git config core.hooksPath .githooks" in unset
    assert elsewhere is not None
    assert "core.hooksPath is '/elsewhere/hooks'" in elsewhere
    assert "git config core.hooksPath .githooks" in elsewhere


def test_the_hooks_path_is_read_from_the_checkouts_git_configuration(
    git_repository: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    empty_global = tmp_path / "empty-gitconfig"
    empty_global.touch()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_global))

    assert check_quality.configured_hooks_path(git_repository) is None

    git(git_repository, "config", "core.hooksPath", ".githooks")

    assert check_quality.configured_hooks_path(git_repository) == ".githooks"


def test_the_locked_pre_commit_refuses_to_install_under_a_hooks_path(
    git_repository: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``pre-commit install`` refuses, and writes nothing, under ``core.hooksPath``.

    The development setup relies on this refusal: a checkout's own
    ``pre-commit install`` cannot then rebind the hooks every checkout shares.
    pre-commit has announced an ``install`` that uses the hooks Git 2.54 reads
    from its configuration, which may not refuse. If an upgrade fails this
    test, read the new ``install``: which file it writes, and which command.
    Then either have ``check_quality.py`` warn about a ``hook.*`` entry that
    runs on ``pre-commit`` or ``pre-push``, or hold ``uv.lock`` below that
    release, and correct what README.md and AGENTS.md say of the refusal.
    """
    # pre-commit makes its store even to refuse, by default in the user's cache.
    monkeypatch.setenv("PRE_COMMIT_HOME", str(tmp_path / "pre-commit-home"))
    (git_repository / ".pre-commit-config.yaml").write_text("repos: []\n")
    git(git_repository, "config", "core.hooksPath", ".githooks")
    shared_config = git_repository / ".git" / "config"
    before = shared_config.read_bytes()

    refused = subprocess.run(
        [sys.executable, "-m", "pre_commit", "install"],
        cwd=git_repository,
        capture_output=True,
        text=True,
    )

    assert refused.returncode != 0
    # Refused for the hooks path, not failed for some other reason.
    assert "core.hooksPath" in refused.stdout + refused.stderr
    assert shared_config.read_bytes() == before
    assert not (git_repository / ".githooks").exists()
    assert not (git_repository / ".git" / "hooks" / "pre-commit").exists()


def test_a_misconfigured_hooks_path_warns_without_failing_the_gate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv(check_quality.PRE_COMMIT_TO_REF, raising=False)
    monkeypatch.setattr(check_quality, "configured_hooks_path", lambda _checkout: None)
    calls = record_gates(monkeypatch)

    assert check_quality.main(["--skip-tests"]) == 0

    assert "core.hooksPath is unset" in capsys.readouterr().err
    assert "Lockfile" in [gate.name for gate in calls]


def test_hooks_path_only_warns_and_runs_no_gate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv(check_quality.PRE_COMMIT_TO_REF, "abc123")
    monkeypatch.setattr(
        check_quality, "configured_hooks_path", lambda _checkout: "/elsewhere"
    )
    calls = record_gates(monkeypatch)

    assert check_quality.main(["--hooks-path-only"]) == 0

    assert "core.hooksPath is '/elsewhere'" in capsys.readouterr().err
    assert calls == []


def test_the_tracked_hooks_path_gives_no_warning(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(
        check_quality, "configured_hooks_path", lambda _checkout: ".githooks"
    )

    assert check_quality.main(["--hooks-path-only"]) == 0

    assert capsys.readouterr().err == ""


def test_ci_gets_no_hooks_path_warning(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(check_quality, "configured_hooks_path", lambda _checkout: None)

    assert check_quality.main(["--hooks-path-only"]) == 0

    assert capsys.readouterr().err == ""


def test_a_missing_git_gives_no_hooks_path_warning(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert check_quality.main(["--hooks-path-only"]) == 0

    assert capsys.readouterr().err == ""


def test_the_pushed_revision_leaves_the_warning_to_its_own_gate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv(check_quality.PRE_COMMIT_TO_REF, "abc123")
    monkeypatch.setattr(check_quality, "configured_hooks_path", lambda _checkout: None)
    record_gates(monkeypatch)

    assert check_quality.main(["--skip-tests"]) == 0

    assert "core.hooksPath" not in capsys.readouterr().err


# --- The tracked hook scripts ------------------------------------------------

FAKE_UV = """#!/bin/sh
record="$DASHPOT_FAKE_UV_RECORD"
printf 'cwd=%s\\n' "$(pwd -P)" >> "$record"
for argument in "$@"; do printf 'arg=%s\\n' "$argument" >> "$record"; done
printf 'stdin=%s\\n' "$(cat)" >> "$record"
printf 'end\\n' >> "$record"
"""


@dataclass(frozen=True, slots=True)
class HookCall:
    """One run of ``uv`` a tracked hook script made."""

    cwd: Path
    arguments: list[str]
    stdin: str


def recorded_hook_calls(record: Path) -> list[HookCall]:
    """Every ``uv`` run the fake recorded, oldest first."""
    calls: list[HookCall] = []
    cwd, arguments, stdin = Path(), [], ""
    for line in record.read_text().splitlines():
        key, _, value = line.partition("=")
        if key == "cwd":
            cwd, arguments, stdin = Path(value), [], ""
        elif key == "arg":
            arguments.append(value)
        elif key == "stdin":
            stdin = value
        elif line == "end":
            calls.append(HookCall(cwd, arguments, stdin))
        else:
            stdin += "\n" + line
    return calls


def hook_call(hook_type: str, *remaining: str) -> list[str]:
    """The ``uv`` arguments a tracked hook script passes, in any checkout."""
    return [
        "run",
        "--locked",
        "pre-commit",
        "hook-impl",
        "--config=.pre-commit-config.yaml",
        f"--hook-type={hook_type}",
        "--",
        *remaining,
    ]


class HookedRepository(NamedTuple):
    """A repository running the tracked hooks, and where the fake ``uv`` records."""

    checkout: Path
    record: Path


@pytest.fixture
def hooked_repository(
    git_repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> HookedRepository:
    """A repository running the tracked hooks, and the fake ``uv``'s record."""
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    fake_uv = bin_directory / "uv"
    fake_uv.write_text(FAKE_UV)
    fake_uv.chmod(0o755)
    record = tmp_path / "uv-record"
    record.touch()
    monkeypatch.setenv("PATH", f"{bin_directory}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DASHPOT_FAKE_UV_RECORD", str(record))

    shutil.copytree(PROJECT_ROOT / ".githooks", git_repository / ".githooks")
    git(git_repository, "config", "core.hooksPath", ".githooks")
    git(git_repository, "add", ".githooks")
    git(git_repository, "commit", "-q", "-m", "Track the hooks")
    return HookedRepository(git_repository, record)


def test_each_checkout_runs_pre_commit_from_its_own_root(
    hooked_repository: HookedRepository, tmp_path: Path
) -> None:
    main_checkout, record = hooked_repository
    linked = tmp_path / "linked"
    git(main_checkout, "worktree", "add", "-q", "-b", "feature", str(linked))

    git(linked, "commit", "-q", "--allow-empty", "-m", "From the linked Worktree")
    git(main_checkout, "worktree", "remove", str(linked))
    git(main_checkout, "commit", "-q", "--allow-empty", "-m", "After its removal")

    first, from_linked, after_removal = recorded_hook_calls(record)
    for call, checkout in (
        (first, main_checkout),
        (from_linked, linked),
        (after_removal, main_checkout),
    ):
        assert call.cwd == checkout.resolve()
        assert call.arguments == hook_call("pre-commit")


def test_pre_push_passes_the_pushed_refs_on(
    hooked_repository: HookedRepository, tmp_path: Path
) -> None:
    checkout, record = hooked_repository
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(checkout, "remote", "add", "origin", str(remote))
    head = git(checkout, "rev-parse", "HEAD")

    git(checkout, "push", "-q", "origin", "main")

    push = recorded_hook_calls(record)[-1]
    assert push.cwd == checkout.resolve()
    assert push.arguments == hook_call("pre-push", "origin", str(remote))
    assert push.stdin == f"refs/heads/main {head} refs/heads/main {'0' * 40}"


def test_pre_push_runs_pre_commit_once_for_each_ref_and_once_for_none(
    hooked_repository: HookedRepository, tmp_path: Path
) -> None:
    checkout, record = hooked_repository
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(checkout, "remote", "add", "origin", str(remote))
    git(checkout, "branch", "topic")
    head = git(checkout, "rev-parse", "HEAD")
    record.write_text("")

    git(checkout, "push", "-q", "origin", "main", "topic")

    pushes = recorded_hook_calls(record)
    assert sorted(push.stdin for push in pushes) == [
        f"refs/heads/{branch} {head} refs/heads/{branch} {'0' * 40}"
        for branch in ("main", "topic")
    ]

    record.write_text("")
    git(checkout, "push", "-q", "origin", "main", "topic")

    up_to_date = recorded_hook_calls(record)
    assert [push.stdin for push in up_to_date] == [""]
    for push in (*pushes, *up_to_date):
        assert push.cwd == checkout.resolve()
        assert push.arguments == hook_call("pre-push", "origin", str(remote))


# --- A push through the tracked hook, pre-commit and the gate ----------------

HOME = f"/home/{'realname'}"

# Runs pre-commit and the three scripts for real, through the tests' own Python,
# and passes every other gate. A build leaves the archives the gate looks for.
# Each ref of a push runs the scripts five times at most, and no test pushes more
# than three, so a gate that keeps starting itself is stopped rather than left to
# run without end.
PUSH_UV = f"""#!/bin/sh
if [ "$1" = build ]; then
    for last in "$@"; do :; done
    mkdir -p "$last" && touch "$last/dashpot.whl" "$last/dashpot.tar.gz"
    exit
fi
[ "$1 $2" = "run --locked" ] || exit 0
shift 2
case "$1 $2" in
    "pre-commit hook-impl")
        shift
        exec {shlex.quote(sys.executable)} -m pre_commit "$@" ;;
    "python scripts/check_quality.py" | "python scripts/check_local_paths.py" | \\
    "python scripts/check_signatures.py")
        shift
        printf '%s\\n' "$*" >> "$DASHPOT_PUSH_RECORD"
        [ "$(wc -l < "$DASHPOT_PUSH_RECORD")" -le 15 ] || exit 1
        exec {shlex.quote(sys.executable)} "$@" ;;
esac
"""

PUSH_CONFIG = """repos:
  - repo: local
    hooks:
      - id: full-quality-gate
        name: pushed revision quality gate
        entry: uv run --locked python scripts/check_quality.py --skip-tests
        language: system
        always_run: true
        pass_filenames: false
        stages: [pre-push]
"""


@dataclass(frozen=True, slots=True)
class PushingRepository:
    """A disposable checkout whose pushes, to a bare repository, run the real gate."""

    checkout: Path
    remote: Path
    record: Path

    def commit(self, name: str, text: str, message: str = "Write a file") -> str:
        """Commit a file with no commit hook, as ``--no-verify`` does."""
        (self.checkout / name).write_text(text)
        git(self.checkout, "add", name)
        git(self.checkout, "commit", "-q", "--no-verify", "-m", message)
        return git(self.checkout, "rev-parse", "HEAD")

    def branch(self, name: str, text: str) -> str:
        """Start a Branch at ``main`` with one commit, writing ``text`` to a file."""
        git(self.checkout, "switch", "-q", "-C", name, "main")
        return self.commit(f"{name}.md", text)

    def push(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Push through the hooks, forgetting what earlier pushes ran."""
        self.record.write_text("")
        return subprocess.run(
            ["git", "push", *arguments],
            cwd=self.checkout,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def ran(self) -> list[str]:
        """Each run of the three scripts the last push made, in order."""
        return self.record.read_text().splitlines()

    def pushes_read(self) -> list[str]:
        """The revision of each check of pushed commits the last push made, in order."""
        return [
            line.split()[2]
            for line in self.ran()
            if line.startswith("scripts/check_local_paths.py --pushed")
        ]

    def at_remote(self, branch: str) -> str:
        """The commit the remote has for a Branch, or an empty string."""
        return git(
            self.remote,
            "for-each-ref",
            "--format=%(objectname)",
            f"refs/heads/{branch}",
        )


@pytest.fixture
def pushing_repository(
    git_repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> PushingRepository:
    """A disposable checkout with ``main`` pushed, and the real gate on its hooks.

    It signs every commit unless told not to.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    fake_uv = bin_directory / "uv"
    fake_uv.write_text(PUSH_UV)
    fake_uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_directory}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DASHPOT_PUSH_RECORD", str(tmp_path / "push-record"))
    monkeypatch.setenv("PRE_COMMIT_HOME", str(tmp_path / "pre-commit"))
    for name in ("SKIP", "PRE_COMMIT_ALLOW_NO_CONFIG"):
        monkeypatch.delenv(name, raising=False)

    shutil.copytree(PROJECT_ROOT / ".githooks", git_repository / ".githooks")
    (git_repository / "scripts").mkdir()
    for name in ("check_quality.py", "check_local_paths.py", "check_signatures.py"):
        shutil.copy(PROJECT_ROOT / "scripts" / name, git_repository / "scripts" / name)
    (git_repository / ".pre-commit-config.yaml").write_text(PUSH_CONFIG)
    use_made_up_signatures(git_repository, tmp_path / "signer")
    git(git_repository, "config", "commit.gpgsign", "true")
    git(git_repository, "add", "--all")
    git(git_repository, "commit", "-q", "-m", "Set up the gate")
    remote = init_repository(tmp_path / "remote.git")
    git(remote, "config", "core.bare", "true")
    git(git_repository, "remote", "add", "origin", str(remote))
    git(git_repository, "push", "-q", "origin", "main")
    git(git_repository, "config", "core.hooksPath", ".githooks")
    git(git_repository, "switch", "-q", "-c", "topic")
    return PushingRepository(git_repository, remote, tmp_path / "push-record")


def test_a_new_branch_is_refused_for_a_path_an_earlier_commit_adds(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    adding = repository.commit("note.md", f"{HOME}/x\n")
    removing = repository.commit("note.md", "Clean\n")

    refused = repository.push("origin", "topic")

    assert refused.returncode != 0
    assert f"commit {adding[:12]}: note.md:1: local path {HOME}:" in refused.stdout
    assert f"{HOME}/" not in refused.stdout
    assert repository.at_remote("topic") == ""

    # Rewritten into one clean commit, the same Branch goes through.
    git(repository.checkout, "reset", "-q", "--soft", "main")
    git(repository.checkout, "commit", "-q", "--no-verify", "-m", "Write a note")
    accepted = repository.push("origin", "topic")

    assert accepted.returncode == 0, accepted.stdout
    head = git(repository.checkout, "rev-parse", "HEAD")
    assert repository.at_remote("topic") == head != removing
    base = git(repository.checkout, "rev-parse", "main")
    assert repository.ran() == [
        "scripts/check_quality.py --skip-tests",
        f"scripts/check_local_paths.py --pushed {head} --published {base}",
        f"scripts/check_signatures.py --pushed {head} --published {base}",
        "scripts/check_quality.py --skip-tests",
        "scripts/check_local_paths.py --tracked",
    ]


def test_the_revision_pushed_is_checked_and_not_the_working_tree(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    repository.commit("note.md", "Clean\n")
    (repository.checkout / "note.md").write_text(f"{HOME}/x\n")
    git(repository.checkout, "add", "note.md")

    assert repository.push("origin", "topic").returncode == 0

    git(repository.checkout, "reset", "-q", "--hard")
    # Public already, so only the revision's own files show it.
    public = repository.commit("old.md", f"{HOME}/x\n")
    git(repository.checkout, "update-ref", "refs/remotes/origin/old", public)
    repository.commit("note.md", "Still clean\n")
    git(repository.checkout, "switch", "-q", "main")

    refused = repository.push("origin", "topic")

    assert refused.returncode != 0
    assert f"\nold.md:1: local path {HOME}:" in refused.stdout
    assert "commit " not in refused.stdout.partition("==> Local paths\n")[2]
    assert git(repository.checkout, "worktree", "list").count("\n") == 0


def test_a_force_push_after_a_rebase_reads_the_replayed_commits_only(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    repository.commit("note.md", "Clean\n")
    assert repository.push("origin", "topic").returncode == 0
    git(repository.checkout, "switch", "-q", "main")
    # What `main` gained since is public, whatever it holds.
    advanced = repository.commit("old.md", f"{HOME}/x\n")
    repository.commit("old.md", "Clean\n")
    git(repository.checkout, "push", "-q", "--no-verify", "origin", "main")
    git(repository.checkout, "switch", "-q", "topic")
    git(repository.checkout, "rebase", "-q", "main")

    accepted = repository.push("--force-with-lease", "origin", "topic")

    assert accepted.returncode == 0, accepted.stdout
    assert advanced[:12] not in accepted.stdout

    adding = repository.commit("note.md", f"{HOME}/x\n")
    repository.commit("note.md", "Clean again\n")
    git(repository.checkout, "commit", "-q", "--amend", "--no-verify", "-m", "Amended")
    refused = repository.push("--force-with-lease", "origin", "topic")

    assert refused.returncode != 0
    assert refused.stdout.count("local path ") == 1
    assert f"commit {adding[:12]}: note.md:1:" in refused.stdout


def test_a_push_to_a_remote_never_fetched_reads_the_revision_and_its_history(
    pushing_repository: PushingRepository, tmp_path: Path
) -> None:
    repository = pushing_repository
    repository.commit("note.md", "Clean\n")
    other = init_repository(tmp_path / "other.git")
    git(other, "config", "core.bare", "true")
    git(repository.checkout, "remote", "add", "other", str(other))
    git(repository.checkout, "switch", "-q", "main")
    # Neither tracked at the pushed revision nor committed.
    (repository.checkout / "stray.md").write_text(f"{HOME}/x\n")
    git(repository.checkout, "add", "stray.md")

    accepted = repository.push("other", "topic")

    # pre-commit names no revision here, so the gate takes the ref's.
    assert accepted.returncode == 0, accepted.stdout
    assert repository.ran()[1:] == [
        "scripts/check_local_paths.py --pushed refs/heads/topic",
        "scripts/check_signatures.py --pushed refs/heads/topic",
        "scripts/check_quality.py --skip-tests",
        "scripts/check_local_paths.py --tracked",
    ]

    git(repository.checkout, "rm", "-q", "--force", "stray.md")
    git(repository.checkout, "switch", "-q", "topic")
    adding = repository.commit("note.md", f"{HOME}/x\n")
    repository.commit("note.md", "Clean again\n")
    git(repository.checkout, "update-ref", "-d", "refs/remotes/other/topic")
    refused = repository.push("other", "topic:again")

    assert refused.returncode != 0
    assert f"commit {adding[:12]}: note.md:1:" in refused.stdout


def test_deleting_a_branch_runs_no_gate(pushing_repository: PushingRepository) -> None:
    repository = pushing_repository
    repository.commit("note.md", "Clean\n")
    assert repository.push("origin", "topic").returncode == 0
    repository.commit("note.md", f"{HOME}/x\n")

    assert repository.push("origin", "--delete", "topic").returncode == 0

    assert repository.at_remote("topic") == ""
    assert repository.ran() == []


def test_a_path_in_a_commit_message_is_refused(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    adding = repository.commit("note.md", "Clean\n", f"Write a note\n\nIn {HOME}/x")
    repository.commit("note.md", "Clean again\n")

    refused = repository.push("origin", "topic")

    assert refused.returncode != 0
    assert f"commit {adding[:12]}: message line 3: local path {HOME}:" in refused.stdout
    assert f"{HOME}/" not in refused.stdout
    assert "mark the commit `reword`" in refused.stdout
    assert repository.at_remote("topic") == ""


def test_an_unsigned_commit_is_refused_until_it_is_signed_again(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    repository.commit("note.md", "Clean\n")
    git(repository.checkout, "commit", "-q", "--amend", "--no-gpg-sign", "-m", "Reword")
    unsigned = git(repository.checkout, "rev-parse", "HEAD")
    repository.commit("note.md", "Clean again\n")

    refused = repository.push("origin", "topic")

    assert refused.returncode != 0
    assert f"commit {unsigned[:12]}: not signed\n" in refused.stdout
    assert refused.stdout.count(": not signed") == 1
    assert repository.at_remote("topic") == ""

    base = git(repository.checkout, "rev-parse", "main")
    command = f"git rebase --force-rebase --gpg-sign {base[:12]}"
    assert f"    {command}\n" in refused.stdout
    git(repository.checkout, *shlex.split(command)[1:])
    accepted = repository.push("origin", "topic")

    assert accepted.returncode == 0, accepted.stdout
    assert repository.at_remote("topic") == git(
        repository.checkout, "rev-parse", "HEAD"
    )


@pytest.mark.parametrize("arguments", [("topic", "zeta"), ("--all",)])
def test_every_branch_of_a_push_is_checked(
    pushing_repository: PushingRepository, arguments: tuple[str, ...]
) -> None:
    repository = pushing_repository
    topic = repository.branch("topic", "Clean\n")
    zeta = repository.branch("zeta", "Clean\n")

    accepted = repository.push("origin", *arguments)

    assert accepted.returncode == 0, accepted.stdout
    assert sorted(repository.pushes_read()) == sorted([topic, zeta])
    assert repository.at_remote("topic") == topic
    assert repository.at_remote("zeta") == zeta


@pytest.mark.parametrize("arguments", [("topic", "zeta"), ("--all",)])
@pytest.mark.parametrize("failing", ["first", "second"])
def test_a_push_is_refused_whichever_of_its_branches_fails(
    pushing_repository: PushingRepository, arguments: tuple[str, ...], failing: str
) -> None:
    repository = pushing_repository
    # Git lists the Branches by name.
    texts = ["Clean\n", "Clean\n"]
    texts[failing == "second"] = f"{HOME}/x\n"
    topic = repository.branch("topic", texts[0])
    zeta = repository.branch("zeta", texts[1])

    refused = repository.push("origin", *arguments)

    assert refused.returncode != 0
    adding = topic if failing == "first" else zeta
    assert f"commit {adding[:12]}: " in refused.stdout
    branch = "topic" if failing == "first" else "zeta"
    assert f"Checking refs/heads/{branch}\n" in refused.stdout
    # The first failure ends the push.
    assert repository.pushes_read() == [topic, zeta][: 1 + (failing == "second")]
    assert repository.at_remote("topic") == repository.at_remote("zeta") == ""


@pytest.mark.parametrize("options", [(), ("-a", "-m", "Release")])
def test_a_tag_pushed_with_a_branch_is_checked(
    pushing_repository: PushingRepository, options: tuple[str, ...]
) -> None:
    repository = pushing_repository
    adding = repository.branch("tagged", f"{HOME}/x\n")
    git(repository.checkout, "tag", *options, "v1")
    repository.branch("topic", "Clean\n")

    refused = repository.push("origin", "topic", "v1")

    assert refused.returncode != 0
    assert f"commit {adding[:12]}: tagged.md:1: local path {HOME}:" in refused.stdout
    assert git(repository.remote, "for-each-ref", "refs/tags") == ""
    assert repository.at_remote("topic") == ""

    git(repository.checkout, "tag", "--force", *options, "v1", "topic")
    accepted = repository.push("origin", "topic", "v1")

    assert accepted.returncode == 0, accepted.stdout
    assert git(repository.remote, "for-each-ref", "refs/tags") != ""


def test_a_deletion_beside_an_update_leaves_the_update_checked(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    old = repository.branch("old", "Clean\n")
    assert repository.push("origin", "old").returncode == 0
    unclean = repository.branch("topic", f"{HOME}/x\n")

    assert repository.push("origin", ":old", "topic").returncode != 0

    assert repository.pushes_read() == [unclean]
    assert repository.at_remote("old") == old
    assert repository.at_remote("topic") == ""

    clean = repository.branch("topic", "Clean\n")
    accepted = repository.push("origin", ":old", "topic")

    assert accepted.returncode == 0, accepted.stdout
    assert repository.pushes_read() == [clean]
    assert repository.at_remote("old") == ""
    assert repository.at_remote("topic") == clean


def test_a_push_with_nothing_to_update_runs_no_gate(
    pushing_repository: PushingRepository,
) -> None:
    repository = pushing_repository
    repository.branch("topic", "Clean\n")
    assert repository.push("origin", "topic").returncode == 0

    up_to_date = repository.push("origin", "topic", "main")

    assert up_to_date.returncode == 0, up_to_date.stdout
    assert repository.ran() == []


def test_every_branch_is_checked_where_the_remote_has_no_common_commit(
    pushing_repository: PushingRepository, tmp_path: Path
) -> None:
    repository = pushing_repository
    other = init_repository(tmp_path / "other.git")
    git(other, "config", "core.bare", "true")
    git(repository.checkout, "remote", "add", "other", str(other))
    repository.branch("topic", "Clean\n")
    unclean = repository.branch("zeta", f"{HOME}/x\n")

    refused = repository.push("other", "topic", "zeta")

    # pre-commit names the ref here, and no revision.
    assert repository.pushes_read() == ["refs/heads/topic", "refs/heads/zeta"]
    assert refused.returncode != 0
    assert f"commit {unclean[:12]}: zeta.md:1:" in refused.stdout
    assert git(other, "for-each-ref") == ""

    git(repository.checkout, "branch", "-q", "--force", "clean", "topic")
    accepted = repository.push("other", "topic", "clean")

    assert accepted.returncode == 0, accepted.stdout
    assert git(other, "for-each-ref").count("refs/heads/") == 2

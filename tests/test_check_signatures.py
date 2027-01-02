from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from factories import git, use_made_up_signatures

# Maintenance scripts are deliberately outside the installed package, and
# check_signatures imports the local-path check beside it as a script does.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT_ROOT), str(PROJECT_ROOT / "scripts")]
from scripts import check_signatures  # ruff: ignore[module-import-not-at-top-of-file]

del sys.path[:2]

SIGNATURE = "-----BEGIN SSH SIGNATURE-----\n bWFkZSB1cA==\n -----END SSH SIGNATURE-----"


@pytest.fixture
def repository(
    git_repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """An empty checkout, as the working directory, that signs when asked to."""
    monkeypatch.chdir(git_repository)
    use_made_up_signatures(git_repository, tmp_path / "signer")
    return git_repository


def commit(root: Path, name: str, *options: str) -> str:
    """Commit a file of its own name, unsigned unless told to sign it."""
    (root / name).write_text(f"{name}\n")
    git(root, "add", name)
    git(root, "commit", "-q", "-m", f"Write {name}\n\nIts body.", *options)
    return git(root, "rev-parse", "HEAD")


def publish(root: Path) -> None:
    """Have the remote's ``main`` be at ``HEAD``."""
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def commit_object(root: Path, headers: str = "", message: str = "Change") -> str:
    """Write a commit object with these headers after its own, and return its name."""
    tree = git(root, "hash-object", "-t", "tree", "-w", "/dev/null")
    person = "A Person <person@example.invalid> 1767225600 +0000"
    content = f"tree {tree}\nauthor {person}\ncommitter {person}\n{headers}\n{message}"
    return subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        cwd=root,
        check=True,
        input=content,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.parametrize(
    ("object_format", "header", "other"),
    [("sha1", "gpgsig", "gpgsig-sha256"), ("sha256", "gpgsig-sha256", "gpgsig")],
)
def test_a_signature_no_key_here_could_verify_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    object_format: str,
    header: str,
    other: str,
) -> None:
    git(tmp_path, "init", "-q", f"--object-format={object_format}")
    monkeypatch.chdir(tmp_path)
    signed = commit_object(tmp_path, f"{header} {SIGNATURE}\n")

    assert check_signatures.main(["--pushed", signed]) == 0
    assert capsys.readouterr().err == ""

    # The header of the other hash signs no commit of this repository.
    unsigned = commit_object(tmp_path, f"{other} {SIGNATURE}\n")
    assert check_signatures.main(["--pushed", unsigned]) == 1


@pytest.mark.parametrize(
    ("headers", "message"),
    [
        pytest.param("", f"Quote one\n\ngpgsig {SIGNATURE}\n", id="in-the-message"),
        pytest.param("", f"gpgsig {SIGNATURE}\n", id="first-in-the-message"),
        pytest.param(
            f"mergetag object {'0' * 40}\n type commit\n tag v1\n \n Release\n"
            f" {SIGNATURE}\n gpgsig {SIGNATURE}\n",
            "Merge v1",
            id="of-a-merged-tag",
        ),
        pytest.param("x-gpgsig made up\n", "Change", id="another-header"),
    ],
)
def test_a_signature_that_is_not_the_commits_own_does_not_count(
    repository: Path, headers: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    unsigned = commit_object(repository, headers, message)

    assert check_signatures.main(["--pushed", unsigned]) == 1
    assert f"commit {unsigned[:12]}: not signed" in capsys.readouterr().err


def test_each_unsigned_commit_is_named_with_how_to_sign_it(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repository, "published")
    publish(repository)
    parent = commit(repository, "a", "-S")
    first = commit(repository, "b")
    commit(repository, "c", "-S")
    second = commit(repository, "d")
    commit(repository, "e", "-S")

    assert check_signatures.main(["--pushed", "HEAD"]) == 1

    assert capsys.readouterr().err.splitlines() == [
        f"commit {first[:12]}: not signed",
        f"commit {second[:12]}: not signed",
        "",
        "`main` accepts only signed commits, and a later signed commit does not help. "
        "On the Branch that holds them, at the top of its checkout, sign them and "
        "the commits after them, then push again:",
        "",
        f"    git rebase --force-rebase --gpg-sign {parent[:12]}",
        "",
        "That changes no file, so the coverage evidence still stands.",
    ]


def test_a_commit_the_remote_has_is_not_read(repository: Path) -> None:
    published = commit(repository, "a")
    commit(repository, "b", "-S")

    assert check_signatures.main(["--pushed", "HEAD"]) == 1
    assert check_signatures.main(["--pushed", "HEAD", "--published", published]) == 0


def linear(root: Path) -> None:
    """Leave an unsigned commit between signed ones."""
    commit(root, "published", "-S")
    publish(root)
    commit(root, "a", "-S")
    commit(root, "b")
    commit(root, "c", "-S")


def from_the_root(root: Path) -> None:
    """Leave the history's first commit unsigned, where no remote was fetched."""
    commit(root, "a")
    commit(root, "b", "-S")


def after_a_merge(root: Path) -> None:
    """Leave an unsigned commit on top of a signed merge."""
    merge_main(root, "-S")
    commit(root, "b")
    commit(root, "c", "-S")


def merge_main(root: Path, *options: str) -> None:
    """Merge what ``main`` gained into a Branch, changing a file in the merge by hand."""
    commit(root, "published", "-S")
    git(root, "switch", "-q", "-c", "topic")
    commit(root, "a", *options)
    git(root, "switch", "-q", "main")
    commit(root, "gained", "-S")
    publish(root)
    git(root, "switch", "-q", "topic")
    git(root, "merge", "-q", "--no-commit", "main")
    commit(root, "by-hand", *options)


def with_a_merge(root: Path) -> None:
    """Leave a Branch's first commit and its merge of ``main`` unsigned."""
    merge_main(root)
    commit(root, "b", "-S")


def beside_a_signed_side(root: Path) -> None:
    """Leave unsigned only the first side of a merge, where no remote was fetched."""
    commit(root, "base", "-S")
    git(root, "switch", "-q", "-c", "side")
    commit(root, "side", "-S")
    git(root, "switch", "-q", "main")
    commit(root, "a")
    git(root, "merge", "-q", "--no-ff", "-S", "-m", "Merge side", "side")


def with_a_merge_from_the_root(root: Path) -> None:
    """Leave every commit of a history with a merge unsigned, and none published."""
    commit(root, "first")
    git(root, "switch", "-q", "-c", "side")
    commit(root, "side")
    git(root, "switch", "-q", "main")
    commit(root, "other")
    git(root, "merge", "-q", "--no-ff", "-m", "Merge side", "side")


def described(root: Path) -> list[str]:
    """Each commit of ``HEAD`` without its name, parents and signature."""
    return git(
        root, "log", "--topo-order", "--format=%T %an %ae %ad %B", "HEAD"
    ).splitlines()


def descends(root: Path, name: str, ancestor: str) -> bool:
    """Whether a commit is, or follows, another."""
    command = ["git", "merge-base", "--is-ancestor", ancestor, name]
    return subprocess.run(command, cwd=root).returncode == 0


@pytest.mark.parametrize(
    "leave_unsigned",
    [
        linear,
        from_the_root,
        after_a_merge,
        with_a_merge,
        beside_a_signed_side,
        with_a_merge_from_the_root,
    ],
)
def test_the_printed_command_signs_the_commits_and_changes_nothing_else(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    leave_unsigned: Callable[[Path], None],
) -> None:
    leave_unsigned(repository)
    before = described(repository)
    merges = git(repository, "rev-list", "--count", "--merges", "HEAD")
    names = git(repository, "rev-list", "HEAD").split()
    unsigned = [
        commit.name
        for commit in check_signatures.read_commits(names)
        if not commit.signed
    ]
    # Each unsigned commit and what follows it; any other has to stay.
    signed_again = {
        name
        for name in names
        if any(descends(repository, name, commit) for commit in unsigned)
    }
    assert check_signatures.main(["--pushed", "HEAD"]) == 1
    (command,) = (
        line.strip()
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("    ")
    )

    subprocess.run(command, shell=True, cwd=repository, check=True)

    assert check_signatures.main(["--pushed", "HEAD"]) == 0
    assert described(repository) == before
    assert git(repository, "rev-list", "--count", "--merges", "HEAD") == merges
    assert git(repository, "status", "--porcelain") == ""
    after = git(repository, "rev-list", "HEAD").split()
    assert set(names) - set(after) == signed_again

"""Whose code a person has said may run, and what an answer does not cover."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from dashpot.codeflow import trust
from dashpot.codeflow.trust import (
    Trust,
    TrustError,
    keep_answer,
    kept_answers,
    take_back,
    trust_directory,
    trust_of,
)
from dashpot.core.git import Git
from factories import add_submodule, git, init_repository, keep_git_directory_apart


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return committed(init_repository(tmp_path.resolve() / "project"))


def committed(root: Path) -> Path:
    (root / "app.py").write_text("x = 1\n")
    git(root, "add", "app.py")
    git(root, "commit", "-qm", "one")
    return root


def asked(checkout: Path) -> Trust:
    return trust_of(checkout, Git(checkout))


def trusted(checkout: Path) -> Path:
    directory = keep_answer(checkout, Git(checkout), is_trusted=True)
    assert asked(checkout) == Trust(True)
    return directory


def refused_as(checkout: Path, *words: str, is_open: bool) -> None:
    found = asked(checkout)
    assert not found.is_given
    assert found.is_open == is_open
    for word in words:
        assert word in found.reason


def test_an_answer_is_kept_outside_the_repository_until_it_is_taken_back(
    repository: Path,
) -> None:
    before = sorted(repository.rglob("*"))
    refused_as(repository, "no one has said", is_open=True)
    # Looking writes nothing at all.
    assert not trust_directory().exists()

    assert trusted(repository) == repository / ".git"

    assert sorted(repository.rglob("*")) == before
    ((kept),) = kept_answers()
    assert kept.record is not None
    assert kept.record.checkout == str(repository)


def test_an_answer_covers_linked_worktrees_and_survives_work(repository: Path) -> None:
    trusted(repository)
    linked = repository.parent / "linked"

    git(repository, "worktree", "add", "-q", "-b", "other", str(linked))
    committed_again = linked / "more.py"
    committed_again.write_text("y = 1\n")
    git(linked, "add", "more.py")
    git(linked, "commit", "-qm", "two")
    git(repository, "config", "user.name", "Someone Else")
    git(repository, "gc", "-q")

    assert asked(linked) == Trust(True)
    assert asked(repository) == Trust(True)
    # Taking it back from one takes it back for all.
    assert take_back(linked, Git(linked)) == repository / ".git"
    refused_as(repository, is_open=True)
    assert take_back(linked, Git(linked)) is None


def test_a_repository_made_again_at_the_same_path_is_another(repository: Path) -> None:
    directory = trusted(repository)
    ((kept),) = kept_answers()
    assert kept.record is not None
    shutil.rmtree(repository)
    committed(init_repository(repository))

    # The system can give the new directory the number of the old one.
    record = json.loads(kept.path.read_text())
    record["inode"] = directory.stat().st_ino
    kept.path.write_text(json.dumps(record))

    refused_as(repository, "another Repository", is_open=True)


def test_a_copy_and_a_repository_moved_to_the_path_are_others(repository: Path) -> None:
    trusted(repository)
    copy = repository.parent / "copy"
    shutil.copytree(repository, copy, symlinks=True)
    refused_as(copy, "no one has said", is_open=True)

    repository.rename(repository.parent / "before")
    copy.rename(repository)

    refused_as(repository, "another Repository", is_open=True)


def test_a_checkout_that_only_names_a_trusted_repository_is_not_of_it(
    repository: Path,
) -> None:
    linked = repository.parent / "linked"
    git(repository, "worktree", "add", "-q", "-b", "other", str(linked))
    trusted(repository)
    planted = repository.parent / "planted"
    planted.mkdir()

    for directory in (repository / ".git", repository / ".git/worktrees/linked"):
        (planted / ".git").write_text(f"gitdir: {directory}\n")
        refused_as(planted, "does not list", is_open=False)
        with pytest.raises(TrustError, match="does not list"):
            keep_answer(planted, Git(planted), is_trusted=True)


def test_a_submodule_is_a_repository_of_its_own(repository: Path) -> None:
    other = committed(init_repository(repository.parent / "other"))
    inner = add_submodule(repository, other, "sub")
    trusted(repository)
    refused_as(inner, "no one has said", is_open=True)

    trusted(inner)
    take_back(repository, Git(repository))

    assert asked(inner) == Trust(True)


def test_a_git_directory_kept_apart_is_trusted_where_the_answer_was_given(
    repository: Path,
) -> None:
    apart = repository.parent / "apart.git"
    keep_git_directory_apart(repository, apart)
    planted = repository.parent / "planted"
    planted.mkdir()
    (planted / ".git").write_text(f"gitdir: {apart}\n")

    assert trusted(repository) == apart

    refused_as(planted, "does not list", is_open=False)


def test_a_no_is_kept_and_can_become_a_yes(repository: Path) -> None:
    keep_answer(repository, Git(repository), is_trusted=False)
    refused_as(repository, "you said not to", is_open=False)

    trusted(repository)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ('{"version": 2}', "newer Dashpot"),
        ("{", "cannot be read"),
        ("[]", "cannot be read"),
        ('{"version": 1}', "cannot be read"),
        ("[" * 100_000, "cannot be read"),
    ],
)
def test_an_answer_that_cannot_be_read_is_no_trust(
    repository: Path, text: str, reason: str
) -> None:
    trusted(repository)
    ((kept),) = kept_answers()
    kept.path.write_text(text)

    refused_as(repository, reason, is_open=False)
    with pytest.raises(TrustError, match="dashpot trust remove"):
        keep_answer(repository, Git(repository), is_trusted=True)
    # It is there to be seen, and to be taken back.
    assert [one.record for one in kept_answers()] == [None]
    assert take_back(repository, Git(repository)) == kept.path
    trusted(repository)


def test_what_cannot_be_looked_at_is_no_trust_and_says_why(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted(repository)

    def fails(directory: Path) -> dict[str, str]:
        raise PermissionError(13, "Permission denied", str(directory))

    with monkeypatch.context() as patched:
        patched.setattr(trust, "_entries", fails)
        refused_as(repository, "cannot be told", "Permission denied", is_open=False)
        with pytest.raises(TrustError, match="Permission denied"):
            keep_answer(repository, Git(repository), is_trusted=True)
    refused_as(repository.parent, "cannot be told", is_open=False)
    monkeypatch.setenv("PATH", "")
    refused_as(repository, "cannot be told", is_open=False)


@pytest.mark.skipif(os.geteuid() == 0, reason="nothing is closed to the superuser")
def test_a_store_that_is_closed_is_no_trust(repository: Path) -> None:
    trusted(repository)
    trust_directory().chmod(0)
    try:
        refused_as(repository, "Permission denied", is_open=False)
        with pytest.raises(TrustError, match="cannot list"):
            list(kept_answers())
        with pytest.raises(TrustError, match="Permission denied"):
            take_back(repository, Git(repository))
    finally:
        trust_directory().chmod(0o700)


def test_an_answer_is_taken_back_for_a_checkout_that_is_gone(repository: Path) -> None:
    # Git would find the one around it, whose answer is another.
    inner = committed(init_repository(repository / "inner"))
    trusted(repository)
    trusted(inner)
    shutil.rmtree(inner)

    assert take_back(inner, Git(repository)) == inner / ".git"

    assert asked(repository) == Trust(True)
    assert take_back(inner, Git(repository)) is None


def test_taking_back_forgets_the_repository_that_is_there_now(
    repository: Path,
) -> None:
    trusted(repository)
    apart = repository.parent / "apart.git"
    other = committed(init_repository(repository.parent / "other"))
    keep_git_directory_apart(other, apart)
    trusted(other)
    shutil.rmtree(other)

    assert take_back(other, Git(repository.parent)) == apart
    assert asked(repository) == Trust(True)

    # Another Repository is now where an answer was given.
    remade = committed(init_repository(other))
    keep_git_directory_apart(remade, repository.parent / "second.git")
    trusted(remade)
    shutil.rmtree(remade)
    committed(init_repository(remade))
    assert take_back(remade, Git(remade)) is None
    # The first one's, and that of the one that was there before.
    assert len(list(kept_answers())) == 2


def test_a_gone_checkout_of_two_repositories_has_to_be_told_apart(
    repository: Path,
) -> None:
    for name in ("first.git", "second.git"):
        other = committed(init_repository(repository.parent / "other"))
        keep_git_directory_apart(other, repository.parent / name)
        trusted(other)
        shutil.rmtree(other)

    with pytest.raises(TrustError, match="name one of those"):
        take_back(other, Git(repository))

    first = repository.parent / "first.git"
    shutil.rmtree(first)
    assert take_back(first, Git(repository)) == first
    assert len(list(kept_answers())) == 1


def test_a_git_directory_in_the_place_of_another_is_told_by_its_inode(
    repository: Path,
) -> None:
    directory = trusted(repository)
    ((kept),) = kept_answers()
    record = json.loads(kept.path.read_text())
    record["inode"] = directory.stat().st_ino + 1
    kept.path.write_text(json.dumps(record))

    refused_as(repository, "another Repository", is_open=True)


def test_a_directory_that_was_a_checkout_inside_another_has_to_be_told_apart(
    repository: Path,
) -> None:
    trusted(repository)
    inner = committed(init_repository(repository / "inner"))
    trusted(inner)
    shutil.rmtree(inner / ".git")

    with pytest.raises(TrustError, match="name one of those"):
        take_back(inner, Git(inner))

    assert take_back(inner / ".git", Git(repository)) == inner / ".git"
    assert asked(repository) == Trust(True)
    # Only the one around it is left to be meant.
    assert take_back(inner, Git(inner)) == repository / ".git"

"""Which language server the Code Map asks, and what has to be trusted first."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, override

import pytest

from dashpot.cli import main
from dashpot.codeflow.git import checkout_git
from dashpot.codeflow.language import ServerProgram
from dashpot.codeflow.model import PassedOver
from dashpot.codeflow.places import checkouts_around, holding_checkout
from dashpot.codeflow.programs import (
    Choice,
    choose_server,
    no_server_error,
    trust_question,
)
from dashpot.codeflow.python.language import Python
from dashpot.codeflow.trust import TRUSTED, Trust, kept_answers
from factories import add_submodule, git, init_repository

UNTRUSTED = Trust(is_given=False, reason="not yet", is_open=True)


class Fake(Python):
    """Python with a server that runs no code of the project's, and one that does."""

    servers = (
        ServerProgram("good", ("good", "serve"), "get good"),
        ServerProgram("eager", ("eager-server",), "get eager", runs_the_project=True),
    )


def program(directory: Path, name: str = "good") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    found = directory / name
    found.write_text("#!/bin/sh\n")
    found.chmod(0o755)
    return found


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("UV_PROJECT_ENVIRONMENT", raising=False)
    root = tmp_path.resolve() / "checkout"
    root.mkdir()
    return root


def on_path(monkeypatch: pytest.MonkeyPatch, *directories: Path | str) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, directories)))


def choose(root: Path, *others: Path, trusts: Callable[[Path], Trust]) -> Choice:
    return choose_server(Fake(), root, others, trusts)


def untrusted(root: Path, *others: Path) -> Choice:
    return choose(root, *others, trusts=lambda _: UNTRUSTED)


def chosen(choice: Choice) -> tuple[str, ...]:
    assert choice.program is not None
    return choice.program.command


def test_a_persons_own_server_needs_no_trust_and_none_is_asked_for(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, eager = program(tmp_path / "bin"), program(tmp_path / "bin", "eager-server")
    on_path(monkeypatch, tmp_path / "empty", good.parent)

    def never(_: Path) -> Trust:
        raise AssertionError("nothing here depends on trust")

    choice = choose(checkout, trusts=never)

    assert chosen(choice) == (str(good), "serve")
    assert choice.passed_over(checkout) is None
    # One that runs the project's code does need it, wherever it is.
    good.unlink()
    assert untrusted(checkout).program is None
    assert chosen(choose(checkout, trusts=lambda _: TRUSTED)) == (str(eager),)


def test_a_trusted_projects_own_servers_come_before_a_persons(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eager = program(checkout / ".venv/bin", "eager-server")
    mine = program(tmp_path / "bin")
    on_path(monkeypatch, mine.parent)

    assert chosen(choose(checkout, trusts=lambda _: TRUSTED)) == (str(eager),)
    good = program(checkout / ".venv/bin")
    assert chosen(choose(checkout, trusts=lambda _: TRUSTED)) == (str(good), "serve")

    instead = untrusted(checkout)

    assert chosen(instead) == (str(mine), "serve")
    assert not instead.can_ask
    assert instead.passed_over(checkout) == PassedOver(
        (".venv/bin/good", ".venv/bin/eager-server"), "not yet"
    )


def test_a_program_of_the_checkouts_own_needs_trust_however_it_is_reached(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sibling = tmp_path / "sibling"
    own = program(checkout / "bin")
    program(sibling / ".venv/bin")
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "good").symlink_to(own)
    monkeypatch.chdir(own.parent)
    # The checkout's own links, to a program that is itself outside it.
    elsewhere = program(tmp_path / "elsewhere/bin")
    (checkout / "env").symlink_to(elsewhere.parent.parent)
    (checkout / "good").symlink_to(elsewhere)
    chained = tmp_path / "chained"
    chained.mkdir()
    (chained / "good").symlink_to("../checkout/good")
    doubled = tmp_path / "doubled"
    doubled.mkdir()
    (doubled / "good").symlink_to(f"/{checkout}/good")

    for place, owner in (
        (own.parent, checkout),
        (sibling / ".venv/bin", sibling),
        (linked, checkout),
        (checkout / "env/bin", checkout),
        (chained, checkout),
        ("", checkout),
        (doubled, checkout),
    ):
        on_path(monkeypatch, place)
        found = untrusted(checkout, sibling)
        assert found.program is None
        assert found.untrusted == owner
        # A person's own, later on ``PATH``, is used all the same.
        on_path(monkeypatch, place, elsewhere.parent)
        assert chosen(untrusted(checkout, sibling)) == (str(elsewhere), "serve")


def test_each_repository_a_program_is_of_has_to_be_trusted(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = checkout / "sub"
    program(checkout / "bin", "eager-server")
    on_path(monkeypatch, checkout / "bin")

    def only(one: Path) -> Callable[[Path], Trust]:
        return lambda root: TRUSTED if root == one else UNTRUSTED

    # It is of the outer one, and runs the code of the inner one.
    assert choose(inner, checkout, trusts=only(inner)).untrusted == checkout
    assert choose(inner, checkout, trusts=only(checkout)).untrusted == inner
    assert choose(inner, checkout, trusts=lambda _: TRUSTED).program is not None
    asked = untrusted(inner, checkout)
    also = f"(once {inner} is trusted too)"
    assert also in trust_question(asked)
    assert also in str(no_server_error(asked, inner))
    # What is inside the inner one is not of the one around it.
    program(inner / ".venv/bin")
    assert choose(inner, checkout, trusts=only(inner)).program is not None


def test_a_checkout_inside_a_trusted_one_has_to_be_trusted_itself(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = checkout / "vendor/inner"
    found = program(inner / ".venv/bin")
    on_path(monkeypatch, found.parent)

    def outer_only(root: Path) -> Trust:
        return TRUSTED if root == checkout else UNTRUSTED

    assert choose(checkout, trusts=outer_only).program is not None
    (inner / ".git").write_text("gitdir: elsewhere\n")

    choice = choose(checkout, trusts=outer_only)

    assert choice.program is None
    assert choice.untrusted == inner


def test_a_second_server_of_a_project_is_used_where_the_first_may_not_be(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sibling = tmp_path / "sibling"
    first, second = program(sibling / "bin"), program(checkout / "bin")
    on_path(monkeypatch, first.parent, second.parent)

    choice = choose(
        checkout,
        sibling,
        trusts=lambda root: TRUSTED if root == checkout else UNTRUSTED,
    )

    assert chosen(choice) == (str(second), "serve")
    assert [one.path for one in choice.withheld] == [first]


@pytest.mark.parametrize(
    "case", ["variable", "relative", "installed", "listed", "conda"]
)
def test_an_environment_that_shows_whose_it_is_is_that_projects(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    environment = tmp_path.resolve() / "environments/app"
    good = program(environment / "bin")
    marker = environment / ("conda-meta" if case == "conda" else "pyvenv.cfg")
    marker.touch()
    packages = environment / "lib/python3.13/site-packages"
    record = packages / "app-1.dist-info/direct_url.json"
    record.parent.mkdir(parents=True)
    on_path(monkeypatch, good.parent)
    # A directory of another's, and what cannot be read, say nothing.
    record.write_text(json.dumps({"url": (tmp_path / "other").as_uri()}))
    for name, text in (
        ("odd", "["),
        ("number", '{"url": 5}'),
        ("nul", '{"url": "file:///a%00b"}'),
        ("web", '{"url": "https://example.com"}'),
    ):
        (packages / f"{name}-1.dist-info").mkdir()
        (packages / f"{name}-1.dist-info/direct_url.json").write_text(text)
    (packages / "code.pth").write_text("import sys\n/a\0b\n/usr/share\n")
    (packages / "gone.pth").symlink_to(tmp_path / "gone")
    assert untrusted(checkout).program is not None

    if case == "variable":
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(environment))
    elif case == "relative":
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "../environments/app")
    elif case == "listed":
        (packages / "app.pth").write_text(f"{checkout}/src\n")
    else:
        record.write_text(json.dumps({"url": checkout.as_uri()}))

    found = untrusted(checkout)
    assert found.program is None
    assert found.untrusted == checkout


def test_the_question_and_the_refusal_name_all_that_trust_would_let_run(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert str(no_server_error(untrusted(checkout), checkout)) == (
        "no good or eager was found; install good with `get good`"
    )
    good = program(checkout / ".venv/bin")
    eager = program(tmp_path / "bin", "eager-server")
    on_path(monkeypatch, eager.parent)

    choice = untrusted(checkout)

    assert choice.can_ask
    question = trust_question(choice)
    assert f"  good   {good}\n  eager  {eager}\n" in question
    assert f"Trust the Repository at {checkout}?" in question
    odd = replace(choice, untrusted=checkout / "a\n\x1b[2Jb")
    assert "a\\n\\x1b[2Jb?" in trust_question(odd)
    for words in ("may any that the project has later", "every Branch", "stranger"):
        assert words in question
    refusal = str(no_server_error(choice, checkout))
    assert refusal.startswith(f".venv/bin/good and {eager} can run this project's own")
    for words in (
        "any that it has later",
        "not yet",
        f"`dashpot trust add {checkout}`",
        "install good with `get good`",
    ):
        assert words in refusal


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Repository whose own ty, the real one, is the only one there is."""
    root = init_repository(tmp_path.resolve() / "project")
    (root / "app.py").write_text("def run():\n    pass\n\n\nrun()\n")
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/ty").symlink_to(Path(sys.executable).with_name("ty"))
    programs = tmp_path / "programs"
    programs.mkdir()
    found = shutil.which("git")
    assert found is not None
    (programs / "git").symlink_to(found)
    on_path(monkeypatch, programs)
    return root


def at_a_terminal(monkeypatch: pytest.MonkeyPatch, typed: str) -> None:
    class Terminal(io.StringIO):
        @override
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", Terminal(typed))
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)


def mapped(project: Path, output: str = "--print", line: int = 1) -> int:
    return main(["map", f"{project}/app.py:{line}", output])


def test_a_yes_is_asked_for_once_and_has_the_projects_own_server_run(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    linked = project.parent / "linked"
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "one")
    git(project, "worktree", "add", "-q", str(linked))
    (linked / ".venv/bin").mkdir(parents=True)
    (linked / ".venv/bin/ty").symlink_to(project / ".venv/bin/ty")
    at_a_terminal(monkeypatch, "y\n")

    assert mapped(project) == 0

    shown = capsys.readouterr()
    assert shown.err.endswith("takes it back. [y/n] ")
    assert f"  ty  {project}/.venv/bin/ty\n" in shown.err
    assert "called by (1)" in shown.out
    assert "\nty was asked\n" in shown.out
    # Nothing is asked again, here or in another Worktree, which has no answer to
    # give.
    at_a_terminal(monkeypatch, "")
    assert mapped(linked) == 0
    assert mapped(project, "--json") == 0
    shown = capsys.readouterr()
    assert shown.err == ""


@pytest.mark.parametrize(("typed", "is_kept"), [("no\n", True), ("\n", False)])
def test_a_no_is_kept_only_where_it_is_typed(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    typed: str,
    is_kept: bool,
) -> None:
    at_a_terminal(monkeypatch, typed)

    assert mapped(project) == 2

    error = capsys.readouterr().err
    assert ("you said not to" in error) == is_kept
    assert len(list(kept_answers())) == is_kept
    at_a_terminal(monkeypatch, "")
    assert mapped(project) == 2
    assert ("[y/n]" in capsys.readouterr().err) != is_kept


@pytest.mark.parametrize("closed", ["stdin", "stderr"])
def test_nothing_is_asked_without_a_terminal(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    closed: str,
) -> None:
    at_a_terminal(monkeypatch, "y\n")
    monkeypatch.setattr(getattr(sys, closed), "isatty", lambda: False)

    assert mapped(project) == 2

    error = capsys.readouterr().err
    assert error.startswith("dashpot: .venv/bin/ty can run this project's own code")
    assert list(kept_answers()) == []


def test_nothing_is_asked_about_a_line_that_has_nothing_to_map(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    at_a_terminal(monkeypatch, "y\n")

    assert mapped(project, line=99) == 2

    assert "[y/n]" not in capsys.readouterr().err
    assert list(kept_answers()) == []


def test_the_server_of_a_checkout_around_this_one_is_that_ones(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    inner = init_repository(project / "vendor/inner")
    (inner / "app.py").write_text("def run(): ...\n")
    monkeypatch.setenv("PATH", str(project / ".venv/bin"), prepend=":")
    assert main(["trust", "add", str(inner)]) == 0

    assert mapped(inner) == 2
    assert f"`dashpot trust add {project}`" in capsys.readouterr().err

    # A home directory that is kept in Git is no project.
    monkeypatch.setenv("HOME", str(project))
    assert mapped(inner) == 0


def test_no_program_that_a_repository_names_runs_before_it_is_trusted(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = init_repository(project.parent / "source")
    (source / "app.py").write_text("def run(): ...\n")
    git(source, "add", "app.py")
    git(source, "commit", "-qm", "one")
    alone = os.environ["PATH"]
    # Git's own script for submodules needs more programs than Git.
    monkeypatch.setenv("PATH", os.defpath, prepend=":")
    inner = add_submodule(project, source, "sub")
    monkeypatch.setenv("PATH", alone)
    ran = project.parent / "ran"
    watcher = program(project.parent / "watcher", "watch")
    watcher.write_text(f"#!/bin/sh\n: > {ran}\n")
    for root in (project, inner):
        git(root, "config", "core.fsmonitor", str(watcher))
    git(project, "ls-files", "-co")
    assert ran.exists()
    ran.unlink()
    monkeypatch.chdir(inner)

    # One of the person's own, so that the files are listed too.
    on_path(monkeypatch, alone, Path(sys.executable).parent)
    for root in (project, inner):
        assert mapped(root) == 0
        assert main(["trust", "add", str(root)]) == 0
        assert main(["trust", "list"]) == 0
        assert main(["trust", "remove", str(root)]) == 0

    assert not ran.exists()


@pytest.mark.parametrize("place", [".venv/bin", "tools", "linked"])
def test_a_git_of_the_checkouts_own_is_never_run(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    place: str,
) -> None:
    ran = project.parent / "ran"
    for directory in (".venv/bin", "tools", "."):
        program(project / directory, "git").write_text(f"#!/bin/sh\n: > {ran}\n")
    linked = program(project.parent / "linked", "git")
    linked.unlink()
    linked.symlink_to(project / "tools/git")
    usual = os.environ["PATH"]
    on_path(monkeypatch, {"linked": linked.parent}.get(place, place), usual)

    for directory in (project, project.parent):
        monkeypatch.chdir(directory)
        assert mapped(project) == 2
        assert "can run this project's own code" in capsys.readouterr().err
        assert main(["trust", "add", str(project)]) == 0
        assert mapped(project) == 0
        assert main(["trust", "remove", str(project)]) == 0
        capsys.readouterr()

    # It is not run where there is no other, either.
    monkeypatch.chdir(project)
    on_path(monkeypatch, place if place != "linked" else linked.parent)
    assert mapped(project) == 2
    said = capsys.readouterr().err
    assert "no git on PATH can be run here: " in said
    assert "git is the project's own; put another on PATH" in said
    assert not ran.exists()


def test_a_persons_git_that_path_cannot_hold_is_not_called_the_projects(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    place = project.parent / "a:b"
    program(place, "git")
    monkeypatch.chdir(place)
    on_path(monkeypatch, ".")

    assert mapped(project) == 2

    said = capsys.readouterr().err
    assert f"{place}/git is in a directory with ':' in its name; put another" in said


def test_a_git_in_a_projects_environment_elsewhere_is_not_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = project.parent / "ran"
    environment = project.parent / "environment"
    found = program(environment / "bin", "git")
    found.write_text(f"#!/bin/sh\n: > {ran}\n")
    (environment / "pyvenv.cfg").touch()
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(environment))
    monkeypatch.setenv("PATH", str(found.parent), prepend=":")

    assert checkout_git(project).text("rev-parse", "--show-toplevel") == str(project)
    assert not ran.exists()


def test_another_worktrees_git_is_not_run_either(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "one")
    linked = project.parent / "linked"
    git(project, "worktree", "add", "-q", str(linked))
    # A record that cannot be read hides no other.
    (project / ".git/worktrees/a").mkdir()
    (project / ".git/worktrees/a/gitdir").write_bytes(b"\xff")
    other = project.parent / "other"
    git(project, "worktree", "add", "-q", "-b", "third", str(other))
    ran = project.parent / "ran"
    usual = os.environ["PATH"]
    for holder, asked in ((project, linked), (linked, project), (other, linked)):
        found = program(holder / ".venv/bin", "git")
        found.write_text(f"#!/bin/sh\n: > {ran}\n")
        on_path(monkeypatch, found.parent, usual)
        assert checkout_git(asked).text("rev-parse", "--show-toplevel") == str(asked)
    assert not ran.exists()


def test_what_a_person_has_set_for_git_still_holds(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in (("COUNT", "1"), ("KEY_0", "one.two"), ("VALUE_0", "three")):
        monkeypatch.setenv(f"GIT_CONFIG_{name}", value)

    asked = checkout_git(project)

    assert asked.text("config", "--get", "one.two") == "three"
    assert asked.text("config", "--get", "core.fsmonitor") == "false"


def test_trust_for_a_worktree_is_for_the_directory_that_holds_it_and_its_repository(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "one")
    holder = project.parent / "holder"
    holder.mkdir()
    git(project, "clone", "-q", "--bare", str(project), str(holder / ".bare"))
    (holder / ".git").write_text("gitdir: ./.bare\n")
    for place in (holder / "main", project.parent / "outside"):
        git(holder, "worktree", "add", "-q", str(place))
    (holder / ".venv/bin").mkdir(parents=True)
    (holder / ".venv/bin/ty").symlink_to(project / ".venv/bin/ty")
    monkeypatch.setenv("PATH", str(holder / ".venv/bin"), prepend=":")

    assert mapped(holder / "main") == 2
    assert f"`dashpot trust add {holder / 'main'}`" in capsys.readouterr().err
    assert mapped(project.parent / "outside") == 2
    assert main(["trust", "add", str(holder / "main")]) == 0
    assert mapped(holder / "main") == 0
    assert mapped(project.parent / "outside") == 0


def test_no_place_on_path_is_made_of_two_or_followed_for_ever(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = project.parent / "ran"
    program(project / "tools/x", "git").write_text(f"#!/bin/sh\n: > {ran}\n")
    odd = project.parent / "c:tools"
    odd.mkdir()
    looped = project.parent / "looped"
    looped.mkdir()
    (looped / "git").symlink_to("git")
    monkeypatch.chdir(odd)
    on_path(monkeypatch, "x", looped, os.environ["PATH"])

    assert checkout_git(project).text("rev-parse", "--show-toplevel") == str(project)
    assert not ran.exists()


def test_a_directory_that_git_passes_over_is_no_checkout(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    (root / "one/two/.git").mkdir(parents=True)
    found = root / "one/two/bin/ty"

    assert holding_checkout(found, [root / "one"]) == root / "one"
    (root / "one/two/.git/HEAD").touch()
    assert holding_checkout(found, [root / "one"]) == root / "one/two"


def test_a_home_directory_kept_in_git_is_no_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    for name in (".", "one", "two"):
        (home / name / ".git").mkdir(parents=True)
        (home / name / ".git/HEAD").touch()

    assert checkouts_around(home / "one/src") == [home / "one"]
    # It is where it is the checkout asked about.
    assert checkouts_around(home / "src") == [home]


def test_what_is_in_a_home_directory_kept_in_git_is_the_persons_in_its_worktrees_too(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "one")
    linked = project.parent / "linked"
    git(project, "worktree", "add", "-q", str(linked))
    monkeypatch.setenv("PATH", str(project / ".venv/bin"), prepend=":")
    assert mapped(linked) == 2

    home = project.parent / "home"
    home.symlink_to(project)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(project.parent / "state"))

    assert mapped(linked) == 0


@pytest.mark.parametrize("home", [".home", ".", "~"])
def test_a_home_directory_in_a_checkout_makes_nothing_there_the_persons(
    project: Path, monkeypatch: pytest.MonkeyPatch, home: str
) -> None:
    ran = project.parent / "ran"
    program(project / ".venv/bin", "git").write_text(f"#!/bin/sh\n: > {ran}\n")
    monkeypatch.chdir(project)
    monkeypatch.setenv("XDG_STATE_HOME", str(project.parent / "state"))
    monkeypatch.setenv("HOME", home if home == "~" else str(project / home))
    monkeypatch.setenv("PATH", str(project / ".venv/bin"), prepend=":")

    assert mapped(project) == 2
    assert not ran.exists()


def test_a_trusted_repository_inside_another_says_nothing_of_it(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(project, "add", "app.py")
    git(project, "commit", "-qm", "one")
    git(project, "clone", "-q", "--bare", ".", "good.git")
    git(project / "good.git", "worktree", "add", "-q", str(project / "in"))
    monkeypatch.setenv("PATH", str(project / ".venv/bin"), prepend=":")
    assert main(["trust", "add", str(project / "in")]) == 0

    assert mapped(project / "in") == 2
    assert f"`dashpot trust add {project}`" in capsys.readouterr().err


def test_each_repository_is_asked_about_in_turn(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    inner = init_repository(project / "vendor/inner")
    (inner / "app.py").write_text("def run(): ...\n")
    real = Path(sys.executable).with_name("ty")
    (project / ".venv/bin/ty").unlink()
    server = program(project / ".venv/bin", "basedpyright-langserver")
    server.write_text(f"#!/bin/sh\nexec {real} server\n")
    monkeypatch.setenv("PATH", str(server.parent), prepend=":")
    at_a_terminal(monkeypatch, "y\ny\n")

    assert mapped(inner) == 0

    assert capsys.readouterr().err.count("[y/n]") == 2
    assert len(list(kept_answers())) == 2


def test_a_server_finds_no_program_of_a_checkout_that_is_not_trusted(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = project.parent / "ran"
    program(project / "tools", "helper").write_text(f"#!/bin/sh\n: > {ran}\n")
    server = program(project.parent / "mine", "ty")
    real = Path(sys.executable).with_name("ty")
    server.write_text(f'#!/bin/sh\nhelper\nexec {real} "$@"\n')
    monkeypatch.chdir(project)
    usual = os.environ["PATH"]

    for place in ("tools", project / "tools"):
        on_path(monkeypatch, server.parent, place, usual)
        assert mapped(project) == 0
        assert not ran.exists()

    # The project's own server finds them once it may run.
    (project / ".venv/bin/ty").unlink()
    server.rename(project / ".venv/bin/ty")
    assert main(["trust", "add", str(project)]) == 0
    assert mapped(project) == 0
    assert ran.exists()


def test_a_server_is_started_with_no_place_on_path_of_the_checkouts(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = tmp_path / "mine"
    real = Path(sys.executable).with_name("ty")
    server = program(mine, "ty")
    server.write_text(
        f'#!/bin/sh\nprintf %s "$PATH" > {tmp_path}/path\nexec {real} "$@"\n'
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "mine", prepend=":")

    assert mapped(project) == 0

    places = (tmp_path / "path").read_text().split(":")
    assert places[0] == str(mine.resolve())
    assert all(Path(one).is_absolute() for one in places)


def test_a_passed_over_server_is_told_of_beside_the_one_that_was_asked(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mine = project.parent / "mine"
    mine.mkdir()
    (mine / "ty").symlink_to(Path(sys.executable).with_name("ty"))
    monkeypatch.setenv("PATH", str(mine), prepend=":")

    assert mapped(project) == 0
    assert (
        "\nty was asked, and not the project's own .venv/bin/ty: no one has said "
        "that it is trusted\n"
    ) in capsys.readouterr().out
    assert mapped(project, "--json") == 0
    checked: dict[str, Any] = json.loads(capsys.readouterr().out)["checked"]
    assert checked["serverPassedOver"] == {
        "programs": [".venv/bin/ty"],
        "reason": "no one has said that it is trusted",
    }


def test_a_persons_basedpyright_is_asked_once_the_repository_is_trusted(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / ".venv/bin/ty").unlink()
    mine = project.parent / "mine"
    server = program(mine, "basedpyright-langserver")
    # It stands in for the real one, which the dev group does not have.
    real = Path(sys.executable).with_name("ty")
    tee = shutil.which("tee", path=os.defpath)
    told = project.parent / "told"
    server.write_text(f"#!/bin/sh\n[ $1 = --stdio ] && {tee} {told} | {real} server\n")
    (project / "user.py").write_text("from app import run\n\nrun()\n")
    monkeypatch.setenv("PATH", str(mine), prepend=":")

    assert mapped(project) == 2
    assert f"{server} can run this project's own code" in capsys.readouterr().err
    assert main(["trust", "add", str(project)]) == 0
    capsys.readouterr()
    # A project's own one comes first, and runs the project's code as well.
    own = program(project / ".venv/bin", server.name)
    own.write_text(server.read_text())
    fixture = "  parameters that a framework fills by their name"
    assert mapped(project) == 0
    shown = capsys.readouterr().out
    assert "\nbasedpyright was asked\n" in shown
    assert fixture not in shown
    # It answers for a file that the project's settings leave out only if shown it.
    assert f"{project}/user.py" in told.read_text()
    (project / "app.py").write_text("import pytest\n@pytest.fixture\ndef run(): ...\n")
    assert mapped(project, line=3) == 0
    assert fixture in capsys.readouterr().out


def test_trust_is_given_listed_and_taken_back_by_command(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(project / ".venv")
    assert main(["trust", "list"]) == 0
    assert capsys.readouterr().out == "No answers on trust.\n"

    assert main(["trust", "add"]) == 0

    said = capsys.readouterr().out
    assert said.startswith(f"Trusted the Repository at {project}.\n")
    assert "a stranger's" in said
    assert mapped(project) == 0
    capsys.readouterr()
    assert main(["trust", "list"]) == 0
    assert capsys.readouterr().out.startswith(f"trusted      {project}/.git  said on ")
    assert main(["trust", "remove", f"{project}/gone/.."]) == 0
    assert capsys.readouterr().out == f"Forgot the answer on trusting {project}/.git.\n"
    assert main(["trust", "remove"]) == 0
    assert "There is no answer" in capsys.readouterr().out
    assert mapped(project) == 2
    assert main(["trust", "add"]) == 0
    ((kept),) = kept_answers()
    kept.path.write_text("{}")
    capsys.readouterr()
    assert main(["trust", "list"]) == 0
    assert capsys.readouterr().out.startswith(f"no trust     {kept.path}: it cannot")


def test_a_path_is_listed_on_one_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odd = init_repository(project.parent / "odd\n\x1b[31mred")

    assert main(["trust", "add", str(odd)]) == 0
    assert main(["trust", "list"]) == 0

    said = capsys.readouterr().out
    assert said.count("odd\\n\\x1b[31mred") == 3
    assert "\x1b" not in said


def test_trust_is_not_given_outside_a_checkout(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in (project.parent, project / "app.py", project / "gone"):
        assert main(["trust", "add", str(path)]) == 2
        assert f"{path} is not in a Git checkout" in capsys.readouterr().err

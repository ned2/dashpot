"""What differs between a commit and a checkout, as functions, and how it is drawn."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from dashpot.codeflow.changes import (
    ChangedSymbol,
    Changes,
    DeletedFile,
    FileChanges,
    read_changes,
)
from dashpot.codeflow.changes_picture import (
    MOST_IN_ONE,
    MOST_OPENED,
    TESTS,
    about_file,
    draw_changes,
    key_near,
    not_compared,
    not_listed,
    rows_of,
)
from dashpot.codeflow.model import CodeMapError, Symbol
from dashpot.core.git import GitError
from factories import git

CODE = """\
import os

LIMIT = 1


class Box:
    size = 1

    def area(self):
        return self.size

    def lid(self):
        self.open = True


def go():
    return LIMIT


def stop():
    return 0
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "project"
    root.mkdir()
    git(root, "init", "-q")
    for key, value in (
        ("user.name", "Test"),
        ("user.email", "test@example.com"),
        ("commit.gpgsign", "false"),
    ):
        git(root, "config", key, value)
    write(root, "a.py", CODE)
    commit(root)
    return root


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "one")


def read(root: Path) -> Changes:
    return read_changes(root, git(root, "rev-parse", "HEAD"), "x since main", timeout=9)


def only(changes: Changes) -> FileChanges:
    (one,) = changes.files
    return one


def named(one: FileChanges) -> dict[str, str]:
    return {
        found.symbol.name: "new" if found.is_new else "changed" for found in one.symbols
    }


def lines(
    changes: Changes, toggled: Mapping[str, bool] | None = None, width: int = 100
) -> list[str]:
    drawn: list[str] = []
    rows = rows_of(changes, toggled or {})
    for row in draw_changes(changes, rows, width=width).rows:
        line = ""
        for one in row:
            line = line.ljust(one.column) + one.text
        drawn.append(line)
    return drawn


# --- What is compared ------------------------------------------------------------


def test_nothing_differs_in_a_clean_checkout(root: Path) -> None:
    assert read(root).is_nothing


@pytest.mark.parametrize(
    ("was", "now", "expected"),
    [
        ("return LIMIT", "return LIMIT + 1", {"go": "changed"}),
        ("LIMIT = 1", "LIMIT = 2", {"LIMIT": "changed"}),
        ("    size = 1", "    size = 2", {"Box.size": "changed"}),
        # A line of a method is not one of its class's, nor is the field it sets.
        ("self.open = True", "self.open = False", {"Box.lid": "changed"}),
        ("class Box:", "class Box(dict):", {"Box": "changed"}),
        ("def go()", "@once\ndef go()", {"go": "changed"}),
        ("def go()", "def went()", {"went": "new"}),
        (
            "    def lid(self)",
            "    def top(self):\n        pass\n\n    def lid(self)",
            {"Box.top": "new"},
        ),
    ],
)
def test_each_symbol_with_lines_of_its_own_that_differ_is_listed(
    root: Path, was: str, now: str, expected: dict[str, str]
) -> None:
    write(root, "a.py", CODE.replace(was, now))

    one = only(read(root))

    assert named(one) == expected
    assert not one.outside


def test_an_import_is_code_in_none_and_what_is_gone_is_counted(root: Path) -> None:
    write(root, "a.py", CODE.replace("import os", "import re").split("def stop")[0])

    one = only(read(root))

    assert (one.symbols, one.outside, one.deleted) == ((), True, 1)
    assert about_file(one) == "1 deleted, only code outside"


def test_what_only_moved_within_its_file_has_not_changed(root: Path) -> None:
    before, stop = CODE.split("def stop")
    head, rest = before.split("class Box")
    write(root, "a.py", f"{head}def stop{stop}\n\nclass Box{rest}")

    one = only(read(root))

    assert (one.symbols, one.outside, one.deleted) == ((), False, 0)
    assert about_file(one) == "only its order or blank lines"


def test_a_name_defined_twice_is_paired_with_the_one_it_was(root: Path) -> None:
    twice = (
        "if X:\n    def f():\n        return 1\nelse:\n    def f():\n        return 2\n"
    )
    write(root, "b.py", twice)
    commit(root)
    write(root, "b.py", twice.replace("return 1", "return 3") + "\n\ndef f(): ...\n")

    found = only(read(root)).symbols

    assert [(one.symbol.name_line, one.is_new) for one in found] == [
        (2, False),
        (9, True),
    ]


def test_a_part_of_a_property_is_of_the_property(root: Path) -> None:
    code = (
        "class A:\n    @property\n    def x(self):\n        return 1\n\n"
        "    @x.setter\n    def x(self, value):\n        pass\n"
    )
    write(root, "b.py", code)
    commit(root)
    write(root, "b.py", code.replace("pass", "self.y = value"))

    assert named(only(read(root))) == {"A.x": "changed"}


def test_committed_staged_and_untracked_changes_all_count(root: Path) -> None:
    base = git(root, "rev-parse", "HEAD")
    write(root, "committed.py", "def a(): ...\n")
    commit(root)
    write(root, "staged.py", "def b(): ...\n")
    git(root, "add", "staged.py")
    write(root, "loose.py", "def c(): ...\n")
    write(root, ".gitignore", "ignored.py\n")
    write(root, "ignored.py", "def d(): ...\n")

    found = read_changes(root, base, "x", timeout=9)

    assert [(one.path.name, one.is_new) for one in found.files] == [
        ("committed.py", True),
        ("loose.py", True),
        ("staged.py", True),
    ]
    assert found.others == (Path(".gitignore"),)


def test_a_moved_file_is_compared_with_what_it_was(root: Path) -> None:
    (root / "in").mkdir()
    git(root, "mv", "a.py", "in/b.py")
    same = only(read(root))
    write(root, "in/b.py", CODE.replace("return LIMIT", "return 9"))
    edited = only(read(root))

    assert (same.former, same.is_same_text) == (Path("a.py"), True)
    assert about_file(same) == "moved from a.py, same text"
    assert named(edited) == {"go": "changed"}
    assert about_file(edited) == "moved from a.py, 1 changed"


@pytest.mark.parametrize("told", [("add",), ("add", "-N")])
def test_a_file_is_moved_once_git_is_told_of_the_new_one(
    root: Path, told: tuple[str, ...]
) -> None:
    (root / "a.py").rename(root / "b.py")
    git(root, *told, "b.py")

    found = read(root)

    assert about_file(only(found)) == "moved from a.py, same text"
    assert found.deleted == ()


def test_moves_that_cannot_be_told_cost_no_more_than_that(root: Path) -> None:
    write(root, "c.py", "def c(): ...\n")
    commit(root)
    git(root, "mv", "a.py", "b.py")
    write(root, "c.py", "def c(): return 1\n")
    lost = git(root, "rev-parse", "HEAD:a.py")
    write(root, "b.py", CODE + "\n\ndef more(): ...\n")
    git(root, "add", "b.py")
    blob = root / ".git" / "objects" / lost[:2] / lost[2:]
    blob.unlink()

    found = read(root)

    assert {one.path.name: one.is_new for one in found.files} == {
        "b.py": True,
        "c.py": False,
    }
    ((path, reason),) = found.unread
    assert path == Path("a.py")
    assert reason.startswith("cannot read it as it was")
    assert found.warnings
    assert all("listed as new and deleted" in one for one in found.warnings)


def test_what_is_not_checked_out_here_is_not_said_to_be_deleted(root: Path) -> None:
    base = git(root, "rev-parse", "HEAD")
    write(root, "a.py", CODE.replace("return 0", "return 1"))
    commit(root)
    write(root, "new.py", "def new(): ...\n")
    commit(root)
    git(root, "update-index", "--skip-worktree", "a.py", "new.py")
    for name in ("a.py", "new.py"):
        (root / name).unlink()

    found = read_changes(root, base, "x", timeout=9)

    assert (found.deleted, found.others) == ((), ())
    why = "it is not checked out here"
    assert found.unread == ((Path("a.py"), why), (Path("new.py"), why))


def test_a_directory_moved_with_a_link_in_its_place_is_followed(root: Path) -> None:
    write(root, "d/b.py", CODE)
    (root / "a.py").unlink()
    commit(root)
    git(root, "mv", "d", "e")
    (root / "d").symlink_to("e")
    git(root, "add", "-A")

    found = read(root)

    assert about_file(only(found)) == "moved from d/b.py, same text"
    assert found.deleted == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_a_move_from_where_nothing_can_be_read_costs_only_that_file(
    root: Path,
) -> None:
    write(root, "d/b.py", CODE)
    commit(root)
    git(root, "mv", "d", "e")
    write(root, "a.py", CODE.replace("return 0", "return 1"))
    closed = root / "d"
    closed.mkdir(mode=0)
    try:
        found = read(root)
    finally:
        closed.chmod(stat.S_IRWXU)

    assert {one.path: one.former for one in found.files} == {
        Path("a.py"): None,
        Path("e/b.py"): None,
    }
    ((path, reason),) = found.unread
    assert path == Path("d/b.py")
    assert reason.startswith("cannot read it")


@pytest.mark.skipif(sys.platform == "darwin", reason="its file names are UTF-8")
def test_a_name_that_is_not_utf_8_is_not_compared(root: Path) -> None:
    (root / os.fsdecode(b"caf\xe9.py")).write_text("def f(): ...\n")
    commit(root)
    (root / os.fsdecode(b"caf\xe9.py")).write_text("def g(): ...\n")
    (root / os.fsdecode(b"new\xe9.py")).write_text("def g(): ...\n")

    found = read(root)

    assert (found.files, found.deleted, found.others) == ((), (), ())
    assert {reason for _, reason in found.unread} == {
        "cannot find it, as its name is not UTF-8"
    }
    assert len(found.unread) == 2


def test_nothing_is_read_through_a_link_out_of_the_checkout(
    root: Path, tmp_path: Path
) -> None:
    write(root, "d/b.py", "def b(): ...\n")
    commit(root)
    write(tmp_path, "outside/b.py", "SECRET = 1\n")
    shutil.rmtree(root / "d")
    (root / "d").symlink_to(tmp_path / "outside")

    found = read(root)

    assert found.files == ()
    assert found.deleted == (DeletedFile(Path("d/b.py"), 1),)
    assert found.others == (Path("d"),)


def test_a_file_that_gave_way_to_a_directory_is_deleted(root: Path) -> None:
    (root / "a.py").unlink()
    write(root, "a.py/b.py", "def b(): ...\n")

    found = read(root)

    assert only(found).path == Path("a.py/b.py")
    assert found.deleted == (DeletedFile(Path("a.py"), 7),)


def test_a_file_moved_without_git_is_a_new_one_and_a_deleted_one(root: Path) -> None:
    (root / "a.py").rename(root / "b.py")

    found = read(root)

    assert only(found).is_new
    assert found.deleted == (DeletedFile(Path("a.py"), 7),)


def test_a_file_only_untracked_is_compared_with_what_it_was(root: Path) -> None:
    git(root, "rm", "-q", "--cached", "a.py")

    assert read(root).is_nothing


def test_what_was_only_written_again_has_not_changed(root: Path) -> None:
    write(root, "notes.txt", "one\n")
    (root / "link").symlink_to("a.py")
    commit(root)
    for name in ("a.py", "notes.txt"):
        os.utime(root / name, (1, 1))
    (root / "link").unlink()
    (root / "link").symlink_to("a.py")
    assert read(root).is_nothing

    # Nor do line endings count, which Git can be set to change.
    (root / "a.py").write_bytes(CODE.replace("\n", "\r\n").encode())
    assert read(root).is_nothing


def test_a_mode_alone_is_said_to_be_one(root: Path) -> None:
    (root / "a.py").chmod(stat.S_IRWXU)

    assert about_file(only(read(root))) == "only its mode"


def test_what_no_language_reads_is_named_and_so_is_what_cannot_be_read(
    root: Path,
) -> None:
    write(root, "was_bad.py", "def (\n")
    commit(root)
    write(root, "was_bad.py", "def fine(): ...\n")
    write(root, "bad.py", "def (\n")
    (root / "bytes.py").write_bytes(b"\xff\xfe")
    write(root, "README.md", "hello\n")
    (root / "link.py").symlink_to("/etc/passwd")

    found = read(root)

    assert found.files == ()
    assert found.others == (Path("README.md"), Path("link.py"))
    unread = {path.name: why for path, why in found.unread}
    assert unread.keys() == {"bad.py", "bytes.py", "was_bad.py"}
    assert unread["was_bad.py"].startswith("as it was, cannot read was_bad.py")
    (not_read,) = not_listed(found)
    assert not_read == (
        "2 changed files that the Code Map does not read: README.md, link.py"
    )
    (unsure,) = not_compared(found)
    assert unsure.startswith("3 files not compared: bad.py (cannot read bad.py as")


def test_tests_are_told_as_the_projects_settings_tell_them(root: Path) -> None:
    write(root, "pytest.ini", "[pytest]\ntestpaths = checks\n")
    write(root, "checks/test_one.py", "def test_a(): ...\n")
    commit(root)
    write(root, "checks/shared.py", "def help(): ...\n")
    write(root, "b.py", "def b(): ...\n")

    assert {one.path.name: one.in_tests for one in read(root).files} == {
        "b.py": False,
        "shared.py": False,
    }
    write(root, "checks/test_two.py", "def test_b(): ...\n")
    assert {one.path.name for one in read(root).files if one.in_tests} == {
        "shared.py",
        "test_two.py",
    }


def test_no_program_that_the_configuration_names_is_run(
    root: Path, tmp_path: Path
) -> None:
    ran = tmp_path / "ran"
    program = f"sh -c 'echo ran >> {ran}; cat'"
    write(root, ".gitattributes", "*.py filter=my.own diff=odd\n")
    commit(root)
    for key in (
        "filter.my.own.clean",
        "filter.my.own.process",
        "diff.odd.textconv",
        "diff.external",
        "core.fsmonitor",
    ):
        git(root, "config", key, program)
    git(root, "config", "filter.my.own.required", "true")
    write(root, "b.py", "def b(): ...\n")
    # Git reads a file itself where it was written no earlier than the index.
    os.utime(root / ".git" / "index", (1, 1))

    assert only(read(root)).path == Path("b.py")
    assert not ran.exists()


@pytest.mark.parametrize("setting", [b"clean", b"process"])
def test_a_filter_that_cannot_be_named_has_nothing_read(
    root: Path, tmp_path: Path, setting: bytes
) -> None:
    ran = tmp_path / "ran"
    (root / ".gitattributes").write_bytes(b"*.py filter=\xff\n")
    commit(root)
    with (root / ".git" / "config").open("ab") as config:
        config.write(b'[filter "\xff"]\n\t' + setting)
        config.write(f" = \"sh -c 'echo ran >> {ran}; cat'\"\n".encode())
    write(root, "b.py", "def b(): ...\n")
    os.utime(root / ".git" / "index", (1, 1))

    with pytest.raises(CodeMapError, match="its name is not UTF-8"):
        read_changes(root, "HEAD", "x", timeout=9)
    assert not ran.exists()


def test_a_base_that_is_not_there_says_so(root: Path) -> None:
    with pytest.raises(GitError):
        read_changes(root, "0" * 40, "x", timeout=9)


def test_it_tells_how_far_it_is_and_ends_when_it_is_not_wanted(root: Path) -> None:
    for number in range(25):
        write(root, f"m{number:02}.py", "def f(): ...\n")
    told: list[tuple[int, int]] = []
    base = git(root, "rev-parse", "HEAD")
    with pytest.raises(CodeMapError, match="no longer wanted"):
        read_changes(
            root,
            base,
            "x",
            timeout=9,
            is_wanted=lambda: len(told) < 2,
            tell=lambda done, of: told.append((done, of)),
        )

    assert told == [(0, 25), (10, 25)]


# --- How it is drawn -------------------------------------------------------------


def changed(name: str, count: int, *, in_tests: bool = False) -> FileChanges:
    path = Path(name)
    return FileChanges(
        path,
        in_tests,
        symbols=tuple(
            ChangedSymbol(Symbol(f"f{at}", "function", path, at, at, at, 4), at == 1)
            for at in range(1, count + 1)
        ),
    )


def test_the_files_come_first_and_the_tests_are_closed() -> None:
    found = Changes(
        "x since main",
        (changed("b.py", 2), changed("test_b.py", 3, in_tests=True)),
        deleted=(DeletedFile(Path("gone.py"), 4), DeletedFile(Path("none.py"), 0)),
        warnings=("git said: odd",),
    )

    assert lines(found) == [
        "what changed in x since main",
        "2 new or changed in 1 file outside tests, and 3 new or changed in 1 file of tests",
        "",
        "▾ b.py   1 changed, 1 new",
        "    f1   new function :1",
        "    f2   changed function :2",
        "▸ tests  1 file, 3 new or changed",
    ]
    assert [*not_listed(found)] == [
        "4 deleted functions, classes and values: 4 in gone.py",
        "2 deleted files: gone.py, none.py",
    ]
    opened = lines(found, {TESTS: True, "b.py": False})
    assert opened[3:6] == [
        "▸ b.py         1 changed, 1 new",
        "▾ tests        1 file, 3 new or changed",
        "  ▾ test_b.py  2 changed, 1 new",
    ]


def test_tests_alone_are_open() -> None:
    found = Changes("x", (changed("test_b.py", 1, in_tests=True),))

    assert [one.key for one in rows_of(found, {})] == [
        TESTS,
        "test_b.py",
        "test_b.py:f1:1",
    ]


def test_a_large_change_is_not_drawn_whole() -> None:
    big = changed("big.py", MOST_IN_ONE + 1)
    many = [changed(f"m{at:03}.py", 12) for at in range(400)]
    found = Changes("x", (big, *many))

    rows = rows_of(found, {})

    assert len(rows) <= 401 + MOST_OPENED
    assert not rows[0].is_open
    assert rows[1].is_open
    assert not rows[-1].is_open
    assert len(rows_of(found, {"big.py": True})) == len(rows) + MOST_IN_ONE + 1


def test_a_list_of_nothing_says_so_and_every_file_it_leaves_out_has_a_name() -> None:
    found = Changes("x", others=tuple(Path(f"{at}.md") for at in range(23)))

    drawn = " ".join(lines(found))

    (said,) = not_listed(found)
    assert said.startswith("23 changed files that the Code Map does not read: 0.md")
    assert said.endswith("21.md, 22.md")
    assert "nothing that the Code Map reads is new or changed outside tests" in drawn


def test_what_was_selected_stays_or_gives_way_to_what_is_near() -> None:
    both = Changes(
        "x", (changed("a.py", 2), changed("b.py", 1), changed("t.py", 1, in_tests=True))
    )
    before = rows_of(both, {TESTS: True})
    fewer = rows_of(
        Changes("x", (changed("a.py", 1), changed("u.py", 1, in_tests=True))), {}
    )

    assert key_near(fewer, "a.py:f1:1", before) == "a.py:f1:1"
    assert key_near(fewer, "a.py:f2:1", before) == "a.py"
    assert key_near(fewer, "t.py:f1:1", before) == TESTS
    assert key_near(fewer, "b.py", before) == TESTS
    assert key_near(fewer, "never", before) == "a.py"
    assert key_near((), "a.py", before) == ""

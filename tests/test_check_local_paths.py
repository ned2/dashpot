from __future__ import annotations

import gzip
import os
import sys
from pathlib import Path

import pytest

from factories import git

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# The maintenance script is intentionally not part of the installed package.
sys.path.insert(0, str(PROJECT_ROOT))
from scripts import check_local_paths  # ruff: ignore[module-import-not-at-top-of-file]

sys.path.pop(0)

# The hook reads this file too, so a refused path is only ever built here.
NAME = "realname"
INITIAL = "A"
HOME = f"/home/{NAME}"
DASHED = f"-home-{NAME}"
SCRATCHPAD = f"/tmp/claude-{1000}/"


def refused(text: str) -> list[str]:
    return [path.found for path in check_local_paths.local_paths(text)]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        pytest.param(f"cd {HOME}/projects/dashpot", HOME, id="home"),
        pytest.param(f'"path": "{HOME}"', HOME, id="home-alone"),
        pytest.param(f"It ran in {HOME}.", HOME, id="end-of-sentence"),
        pytest.param(f"/home/{NAME}-2.b/x", f"{HOME}-2.b", id="punctuated-name"),
        pytest.param(f"/Users/{NAME}/x", f"/Users/{NAME}", id="macos-home"),
        pytest.param(
            f"/Users/{INITIAL} {NAME}/x", f"/Users/{INITIAL}", id="name-with-a-space"
        ),
        pytest.param(f"/home/me{NAME}/x", f"/home/me{NAME}", id="placeholder-prefix"),
        pytest.param(f"/home/me-{NAME}/x", f"/home/me-{NAME}", id="hyphenated-prefix"),
        pytest.param(f"PATH=/bin:{HOME}/bin", HOME, id="in-a-list-of-paths"),
        pytest.param(f"file://{HOME}/x", HOME, id="file-url"),
        pytest.param(rf"done\n{HOME}/x", HOME, id="after-an-escaped-newline"),
        pytest.param(
            rf"\/home\/{NAME}\/x", rf"\/home\/{NAME}", id="escaped-separators"
        ),
        pytest.param(
            f"directory=%2Fhome%2F{NAME}%2Fx", f"%2Fhome%2F{NAME}", id="percent-encoded"
        ),
        pytest.param(f"a%3D{HOME}/x", HOME, id="after-a-percent-encoded-character"),
        pytest.param(rf"\u001b[0m{HOME}/x", HOME, id="after-a-colour-code"),
        pytest.param(f"~/.claude/projects/{DASHED}-x/a", DASHED, id="dashed"),
        pytest.param(f"%2F{DASHED}-x%2Fa", DASHED, id="dashed-in-a-url"),
        pytest.param(f"-tmp-claude-1000-{DASHED}-x", DASHED, id="dashed-in-dashed"),
        pytest.param(f"-home-me{NAME}-x", f"-home-me{NAME}", id="dashed-prefix"),
        pytest.param(f"{SCRATCHPAD}-var-tmp/x", SCRATCHPAD, id="scratchpad"),
        pytest.param(
            f"/private{SCRATCHPAD}x", f"/private{SCRATCHPAD}", id="macos-scratchpad"
        ),
        pytest.param(
            f"{SCRATCHPAD}$TMPDIR-fixture/x", SCRATCHPAD, id="half-redacted-scratchpad"
        ),
    ],
)
def test_a_local_path_is_refused_and_nothing_more_of_its_line_is_kept(
    text: str, found: str
) -> None:
    assert refused(text) == [found]


@pytest.mark.parametrize("name", check_local_paths.PLACEHOLDER_NAMES)
def test_a_placeholder_name_is_allowed_whatever_its_case(name: str) -> None:
    for home in (f"/home/{name}", f"/Users/{name.title()}"):
        assert refused(f"cd {home}/projects; ls {home}. '{home}'") == []
        dashed = home.replace("/", "-").replace(" ", "-")
        assert refused(f"~/.claude/projects/{dashed}-projects-x {dashed}") == []


@pytest.mark.parametrize(
    "text",
    [
        "$HOME/projects ~/projects",
        "/home/$USER/x /home/<name>/x /home/{name}/x /home/*/x /home/…",
        "$ROOT/home/work ${ROOT}/home/work ~/home/work ./home/work $(pwd)/home/work",
        "https://example.com/home/work",
        "--home-dir=x under-a-home-with-a-space",
        "$ROOT/tmp/claude-1000/$TMPDIR-fixture/x",
        "/tmp/claude-<uid>/x /tmp/claude-$UID/x /tmp/claude-419.log",
        "/var/tmp/claude-659/x",
        "$SCRATCHPAD/themes",
    ],
)
def test_a_placeholder_or_another_path_is_allowed(text: str) -> None:
    assert refused(text) == []


def write(root: Path, name: str, content: str | bytes) -> str:
    """Write a file of the checkout at ``root``, returning its tracked name."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return name


def test_a_refusal_names_the_file_the_line_and_the_placeholder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    clean = write(tmp_path, "clean.md", "cd $HOME/projects\n")
    note = write(
        tmp_path,
        "docs/note.md",
        f"# Note\n\nsecret {HOME}/a {HOME}/b\nand {SCRATCHPAD}x\n",
    )

    assert check_local_paths.main([clean, note]) == 1

    assert capsys.readouterr().err.splitlines() == [
        f"docs/note.md:3: local path {HOME}: write $HOME, ~ or /home/example instead",
        f"docs/note.md:4: local path {SCRATCHPAD}: write $SCRATCHPAD instead",
    ]


def test_a_binary_or_undecodable_file_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    binary = write(tmp_path, "binary", f"\0{HOME}/x".encode())
    latin = write(tmp_path, "latin", f"caf\xe9 {HOME}/x".encode("latin-1"))

    assert check_local_paths.main([binary, latin]) == 0
    assert capsys.readouterr().err == ""


def test_a_gzipped_file_is_read_uncompressed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    content = gzip.compress(f"{{}}\n{HOME}/x\n".encode())
    trace = write(tmp_path, "trace.jsonl.gz", content)
    truncated = write(tmp_path, "truncated.gz", content[:-10])
    misnamed = write(tmp_path, "misnamed.gz", f"{HOME}/x")

    assert check_local_paths.main([trace, truncated, misnamed]) == 1
    assert capsys.readouterr().err.splitlines() == [
        f"trace.jsonl.gz:2: local path {HOME}: write $HOME, ~ or /home/example instead"
    ]


@pytest.mark.parametrize(
    ("rule", "text"),
    list(
        zip(
            check_local_paths.RULES,
            (f"{HOME}/x", f"~/{DASHED}-x", f"{SCRATCHPAD}x"),
            strict=True,
        )
    ),
    ids=["home", "dashed", "scratchpad"],
)
def test_a_trace_is_exempt_by_name_from_only_the_rules_it_breaks(
    rule: check_local_paths.Rule,
    text: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    new = "docs/spikes/measurements/issue-1-new-trace.jsonl"
    every_exempt = frozenset[str]().union(
        *(rule.exempt for rule in check_local_paths.RULES)
    )
    for name in {new, *every_exempt}:
        content = text.encode()
        if name.endswith(".gz"):
            content = gzip.compress(content)
        refused_here = check_local_paths.main([write(tmp_path, name, content)]) == 1
        assert refused_here == (name not in rule.exempt), name


def test_every_exemption_is_still_needed() -> None:
    for rule in check_local_paths.RULES:
        for name in rule.exempt:
            text = check_local_paths.text_of(PROJECT_ROOT / name)
            assert text is not None
            assert check_local_paths.local_paths(text, [rule]), name


# --- The files and commits of a push -----------------------------------------

REFUSED = f"local path {HOME}: write $HOME, ~ or /home/example instead"


def commit(
    root: Path,
    files: dict[str, str | bytes | None],
    *options: str,
    message: str = "Change files",
) -> str:
    """Commit files with the content given, None removing one, and return the commit."""
    for name, content in files.items():
        if content is None:
            (root / name).unlink()
        else:
            write(root, name, content)
    git(root, "add", "--all")
    git(root, "commit", "-q", "--allow-empty", "-m", message, *options)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def published(git_repository: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A checkout whose first commit its remote has, as the working directory."""
    monkeypatch.chdir(git_repository)
    commit(git_repository, {"README.md": "Clean\n"})
    git(git_repository, "update-ref", "refs/remotes/origin/main", "HEAD")
    return git_repository


def pushed(capsys: pytest.CaptureFixture[str], *options: str) -> list[str]:
    """The refusals of a push of ``HEAD``, without the advice that follows them."""
    failed = check_local_paths.main(["--pushed", "HEAD", *options])
    refusals, _, advice = capsys.readouterr().err.partition("\n\n")
    assert failed == bool(refusals) == bool(advice)
    return refusals.splitlines()


def test_every_tracked_file_is_read_from_the_checkout(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(published, "docs/a note.md", f"\n{HOME}/x\n")
    write(published, "removed.md", f"{HOME}/x")
    (published / "link.md").symlink_to("docs/a note.md")
    git(published, "add", "--all")
    (published / "removed.md").unlink()
    write(published, "untracked.md", f"{HOME}/x")

    assert check_local_paths.main(["--tracked"]) == 1

    assert capsys.readouterr().err.splitlines() == [f"docs/a note.md:2: {REFUSED}"]


def test_a_path_a_later_commit_removes_is_refused_at_the_commit_that_adds_it(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adding = commit(published, {"note.md": f"# Note\nsecret {HOME}/a\n"})
    commit(published, {"note.md": f"# A note\nsecret {HOME}/a\n"})
    commit(published, {"note.md": "# A note\n"})

    assert check_local_paths.main(["--tracked"]) == 0
    assert check_local_paths.main(["--pushed", "HEAD"]) == 1

    assert capsys.readouterr().err.splitlines() == [
        f"commit {adding[:12]}: note.md:2: {REFUSED}",
        "",
        "A push publishes every commit in it, so a later commit that removes the "
        "path does not help.",
        "Rewrite each commit named above on the Branch that holds it, for example "
        f"with `git rebase -i --rebase-merges {adding[:12]}^`, then push again.",
        "For a file, mark the commit `edit`, or for a merge add `break` after its "
        "line.",
        "If a remote has the commit already, run `git fetch` for that remote first.",
    ]


def test_each_commit_that_adds_a_path_is_named(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = commit(published, {"note.md": f"{HOME}/a\n"})
    commit(published, {"note.md": None})
    second = commit(published, {"note.md": f"{HOME}/a\n", "b.md": f"{HOME}\n"})

    assert pushed(capsys) == [
        f"commit {first[:12]}: note.md:1: {REFUSED}",
        f"commit {second[:12]}: b.md:1: {REFUSED}",
        f"commit {second[:12]}: note.md:1: {REFUSED}",
    ]


def test_commits_are_held_to_the_hooks_rules_and_exemptions(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exempt = sorted(check_local_paths.RULES[0].exempt)[0]
    line = f"{HOME}/x\n"
    adding = commit(
        published,
        {
            exempt: line,
            "binary": f"\0{line}".encode(),
            "trace.jsonl.gz": gzip.compress(f"{{}}\n{line}".encode()),
            "example.md": "/home/example/x\n",
        },
    )
    os.symlink(f"{HOME}/x", published / "link")
    commit(published, {})

    assert pushed(capsys) == [f"commit {adding[:12]}: trace.jsonl.gz:2: {REFUSED}"]


def test_a_file_that_replaces_a_symlink_is_read(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    os.symlink(f"{HOME}/x", published / "note.md")
    commit(published, {})
    (published / "note.md").unlink()
    adding = commit(published, {"note.md": f"{HOME}/x"})

    assert pushed(capsys) == [f"commit {adding[:12]}: note.md:1: {REFUSED}"]


def test_a_commit_the_remote_has_is_not_read_again(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    public = commit(published, {"note.md": f"{HOME}/a\n"})
    commit(published, {"note.md": f"{HOME}/a\nmore\n"})

    assert len(pushed(capsys)) == 1
    # As the push's own remote reports it, with no Remote-Tracking Branch.
    assert pushed(capsys, "--published", public) == []

    git(published, "update-ref", "refs/remotes/fork/topic", public)
    assert pushed(capsys) == []


def test_a_merge_is_refused_only_for_what_no_parent_has(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(published, "switch", "-q", "-c", "side")
    side = commit(published, {"side.md": f"{HOME}/side\n"})
    git(published, "switch", "-q", "main")
    commit(published, {"main.md": "Clean\n"})
    git(published, "merge", "-q", "--no-ff", "side")

    assert pushed(capsys) == [f"commit {side[:12]}: side.md:1: {REFUSED}"]

    merge = commit(
        published,
        {
            "side.md": f"{HOME}/side\n{HOME}/merge\n",
            "new.md": f"{HOME}/new\n",
        },
        "--amend",
    )

    assert pushed(capsys) == [
        f"commit {side[:12]}: side.md:1: {REFUSED}",
        f"commit {merge[:12]}: new.md:1: {REFUSED}",
        f"commit {merge[:12]}: side.md:2: {REFUSED}",
    ]


def test_with_no_remote_fetched_the_whole_history_is_read(
    git_repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(git_repository)
    root = commit(git_repository, {"note.md": f"{HOME}/a\n"})
    commit(git_repository, {"note.md": "Clean\n"})

    assert check_local_paths.main(["--pushed", "HEAD"]) == 1

    refused = capsys.readouterr().err
    assert refused.startswith(f"commit {root[:12]}: note.md:1: {REFUSED}\n")
    assert "`git rebase -i --rebase-merges --root`" in refused


def test_a_file_name_is_never_read_as_part_of_the_listing(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    names = [":100644 100644 a b M", "HEAD", "tab\there.md"]
    adding = commit(published, dict.fromkeys(names, f"{HOME}/x\n"))

    assert pushed(capsys) == [
        f"commit {adding[:12]}: {name}:1: {REFUSED}" for name in names
    ]


def test_a_path_in_a_commit_message_is_refused_with_how_to_reword_it(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adding = commit(
        published, {}, message=f"Change files\n\nRan in\nsecret {HOME}/a {HOME}/b"
    )
    commit(published, {}, message="Ran in /home/example/a")

    assert check_local_paths.main(["--pushed", "HEAD"]) == 1

    assert capsys.readouterr().err.splitlines() == [
        f"commit {adding[:12]}: message line 4: {REFUSED}",
        "",
        "A push publishes every commit in it, so a later commit that removes the "
        "path does not help.",
        "Rewrite each commit named above on the Branch that holds it, for example "
        f"with `git rebase -i --rebase-merges {adding[:12]}^`, then push again.",
        "For a message, mark the commit `reword`, or for a merge change `-C` to `-c` "
        "on its line.",
        "If a remote has the commit already, run `git fetch` for that remote first.",
    ]


def test_messages_and_files_are_refused_in_the_order_of_the_commits(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = commit(published, {"note.md": f"{HOME}/a\n"})
    second = commit(published, {"b.md": f"{HOME}/b\n"}, message=f"Run {HOME}/b")

    assert check_local_paths.main(["--pushed", "HEAD"]) == 1

    refusals, _, advice = capsys.readouterr().err.partition("\n\n")
    assert refusals.splitlines() == [
        f"commit {first[:12]}: note.md:1: {REFUSED}",
        f"commit {second[:12]}: message line 1: {REFUSED}",
        f"commit {second[:12]}: b.md:1: {REFUSED}",
    ]
    assert f"--rebase-merges {first[:12]}^`" in advice
    assert "For a file, mark" in advice
    assert "For a message, mark" in advice


def test_a_merge_message_and_one_in_another_encoding_are_read(
    published: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(published, "switch", "-q", "-c", "side")
    commit(published, {"side.md": "Clean\n"})
    git(published, "switch", "-q", "main")
    git(published, "merge", "-q", "--no-ff", "-m", f"Merge {HOME}/side", "side")
    merge = git(published, "rev-parse", "HEAD")
    write(published, "message", f"Caf\xe9 {HOME}/x\n".encode("latin-1"))
    git(published, "config", "i18n.commitEncoding", "ISO-8859-1")
    git(published, "commit", "-q", "--allow-empty", "-F", "message")
    latin = git(published, "rev-parse", "HEAD")

    assert pushed(capsys) == [
        f"commit {merge[:12]}: message line 1: {REFUSED}",
        f"commit {latin[:12]}: message line 1: {REFUSED}",
    ]
    assert pushed(capsys, "--published", latin) == []

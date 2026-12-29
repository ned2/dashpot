from __future__ import annotations

import gzip
import sys
from pathlib import Path

import pytest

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

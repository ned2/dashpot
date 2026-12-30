from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from factories import git

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# The maintenance script is intentionally not part of the installed package.
sys.path.insert(0, str(PROJECT_ROOT))
from scripts import check_unreachable  # ruff: ignore[module-import-not-at-top-of-file]

sys.path.pop(0)

SKIPPING = """\
class Pane:
    loading: bool = True

    def settle(self) -> None:
        assert self.loading
        assert not self.loading
        first = 1
        print(first)
"""
EXEMPT = check_unreachable.Exemption("src/pane.py", "Pane.settle", "the test says so")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A small Python project in a Git Repository, for ty to check."""
    root = tmp_path / "checkout"
    (root / "src").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[tool.ty.src]\ninclude = ["src"]\n')
    (root / ".gitignore").write_text("ignored.py\n")
    git(root, "init", "-q")
    return root


def write(root: Path, source: str) -> None:
    (root / "src" / "pane.py").write_text(source)


def contents(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_a_skipped_statement_is_reported_with_its_place_and_the_usual_fix(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(checkout, SKIPPING)
    before = contents(checkout)

    assert check_unreachable.main(checkout, exemptions=()) == 1

    message = capsys.readouterr().err
    assert message.startswith(
        "src/pane.py:7: ty skips this statement and 1 more after it, in Pane.settle\n"
    )
    assert "current_screen(app)" in message
    assert "reread(lambda: ...)" in message
    assert contents(checkout) == before


def test_code_that_ty_checks_throughout_passes(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(checkout, SKIPPING.replace("assert not self.loading", "assert self.loading"))
    # ty does not check an ignored file, so neither does this.
    (checkout / "src" / "ignored.py").write_text(SKIPPING)

    assert check_unreachable.main(checkout, exemptions=()) == 0
    assert capsys.readouterr().err == ""


def test_an_exemption_covers_its_own_function_alone(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(checkout, SKIPPING)
    assert check_unreachable.main(checkout, exemptions=[EXEMPT]) == 0

    write(checkout, f"{SKIPPING}\n{SKIPPING.replace('Pane', 'Other')}")
    assert check_unreachable.main(checkout, exemptions=[EXEMPT]) == 1
    message = capsys.readouterr().err
    assert "src/pane.py:16: " in message
    assert "in Other.settle" in message
    assert "Pane.settle" not in message


def test_an_exemption_that_matches_nothing_fails(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(checkout, "def settle() -> None:\n    print(1)\n")

    assert check_unreachable.main(checkout, exemptions=[EXEMPT]) == 1

    message = capsys.readouterr().err
    assert "ty skips nothing in Pane.settle any more: remove its entry" in message
    # The advice is for skipped code, and there is none.
    assert "current_screen" not in message


def test_a_function_that_ty_never_reaches_is_reported(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        checkout,
        "import sys\n"
        "\n"
        "if sys.version_info < (3, 12):\n"
        "\n"
        "    def older() -> int:\n"
        '        return "not a number"\n'
        "\n"
        "\n"
        "class Pane:\n"
        "    if sys.version_info < (3, 12):\n"
        "        older = True\n"
        "\n"
        "\n"
        "assert sys.version_info < (3, 12)\n"
        "\n"
        "\n"
        "def newer() -> int:\n"
        '    return "not a number"\n',
    )

    assert check_unreachable.main(checkout, exemptions=()) == 1

    message = capsys.readouterr().err
    assert "src/pane.py:5: ty skips this statement, in <module>\n" in message
    assert "src/pane.py:17: ty skips this statement, in <module>\n" in message
    assert "src/pane.py:11: ty skips this statement, in Pane\n" in message


def test_a_check_of_the_modules_name_is_understood(checkout: Path) -> None:
    write(
        checkout,
        'if __name__ == "__main__":\n    print(1)\nelse:\n    print(2)\n',
    )

    assert check_unreachable.skipped_statements(checkout) == []


def test_only_a_statement_a_line_can_go_before_is_probed() -> None:
    source = """\
\"\"\"What the module is for.\"\"\"
from __future__ import annotations
module_level = 1
if module_level:
    in_a_block = 2

def outer(value: int) -> None:
    if value:
        a = 1
    elif value > 1:
        b = 2
    else:
        if value:
            c = 3
    try:
        pass
    except ValueError:
        d = 4
    match value:
        case 1:
            e = 5

    @decorated
    @twice
    def inner() -> None: ...

    class Local:
        field = 6

class Named:
    field = 7

    def method(self) -> None:
        text = \"\"\"
    if value:
\"\"\"; f = 8
"""
    lines = source.split("\n")

    text, places = check_unreachable.probed(source, "src/a.py")

    # Taking the probes out again gives the source back, and it still parses.
    compile(text, "src/a.py", "exec")
    written = text.split("\n")
    assert [
        line for number, line in enumerate(written, 1) if number not in places
    ] == lines
    assert all(
        written[number - 1].strip() == check_unreachable.PROBE for number in places
    )
    assert [
        (place.function, lines[place.line - 1].strip()) for place in places.values()
    ] == [
        ("<module>", "module_level = 1"),
        ("<module>", "if module_level:"),
        ("<module>", "in_a_block = 2"),
        ("<module>", "def outer(value: int) -> None:"),
        ("outer", "if value:"),
        ("outer", "a = 1"),
        ("outer", "b = 2"),
        ("outer", "if value:"),
        ("outer", "c = 3"),
        ("outer", "try:"),
        ("outer", "pass"),
        ("outer", "d = 4"),
        ("outer", "match value:"),
        ("outer", "e = 5"),
        ("outer", "@decorated"),
        ("outer", "class Local:"),
        ("outer.Local", "field = 6"),
        ("<module>", "class Named:"),
        ("Named", "field = 7"),
        ("Named", "def method(self) -> None:"),
        ("Named.method", 'text = """'),
    ]


def test_an_elif_that_ty_checks_is_not_reported_as_skipped(checkout: Path) -> None:
    write(
        checkout,
        "def sign(value: int) -> str:\n"
        "    if value > 0:\n"
        '        return "+"\n'
        "    elif value < 0:\n"
        '        return "-"\n'
        "    else:\n"
        '        return "0"\n',
    )

    assert check_unreachable.skipped_statements(checkout) == []


def altered(
    change: Callable[[list[dict[str, object]]], object],
) -> Callable[[Path], str]:
    """Ask ty as the check does, and pass on its answer changed."""

    def ask(project: Path) -> str:
        items = json.loads(check_unreachable.run_ty(project))
        changed = change(items)
        return json.dumps(items if changed is None else changed)

    return ask


def rename_check(items: list[dict[str, object]]) -> None:
    for item in items:
        item["check_name"] = "revealed"


def reword(items: list[dict[str, object]]) -> None:
    for item in items:
        item["description"] = "The type is Never"


def reveal_everywhere(items: list[dict[str, object]]) -> None:
    for item in items:
        item["description"] = "revealed-type: Revealed type: `str`"


@pytest.mark.parametrize(
    ("ask", "reason"),
    [
        pytest.param(lambda _: "All checks passed!", "cannot read it", id="not-json"),
        pytest.param(lambda _: "3", "cannot read it", id="not-a-list"),
        pytest.param(lambda _: '[{"rule": "x"}]', "cannot read it", id="other-keys"),
        pytest.param(lambda _: "[]", "6 of 6 probes", id="nothing-revealed"),
        pytest.param(altered(rename_check), "6 of 6 probes", id="check-renamed"),
        pytest.param(altered(reword), "6 of 6 probes", id="reworded"),
        pytest.param(
            altered(lambda items: items[1:]), "1 of 6 probes", id="a-probe-missing"
        ),
        pytest.param(
            altered(reveal_everywhere), "no longer skips", id="nothing-is-never"
        ),
    ],
)
def test_an_answer_that_measures_nothing_fails(
    checkout: Path,
    capsys: pytest.CaptureFixture[str],
    ask: Callable[[Path], str],
    reason: str,
) -> None:
    write(checkout, "def settle() -> None:\n    print(1)\n    print(2)\n")

    assert check_unreachable.main(checkout, ask=ask, exemptions=()) == 1

    message = capsys.readouterr().err
    assert message.startswith("ty's output changed, so skipped code was not checked")
    assert reason in message


def test_a_ty_that_cannot_run_fails_with_what_it_said(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(checkout, SKIPPING)
    with (checkout / "pyproject.toml").open("a") as settings:
        settings.write("[tool.ty]\nno-such-setting = 1\n")

    assert check_unreachable.main(checkout, exemptions=()) == 1

    message = capsys.readouterr().err
    assert message.startswith("Skipped code was not checked: ty exited with code 2")
    assert "no-such-setting" in message


def test_the_copy_is_removed_when_the_check_fails(checkout: Path) -> None:
    write(checkout, SKIPPING)
    copies: list[Path] = []

    def ask(project: Path) -> str:
        assert check_unreachable.PROBE in (project / "src" / "pane.py").read_text()
        copies.append(project)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        check_unreachable.main(checkout, ask=ask, exemptions=())

    (copy,) = copies
    assert not copy.exists()


def test_problems_come_one_a_function_in_the_order_of_the_code() -> None:
    skipped = [
        check_unreachable.Statement("src/a.py", 3, "first"),
        check_unreachable.Statement("src/a.py", 4, "first"),
        check_unreachable.Statement("src/a.py", 9, "second"),
        check_unreachable.Statement("src/b.py", 2, "first"),
    ]

    assert check_unreachable.problems(
        skipped, [check_unreachable.Exemption("src/a.py", "first", "")]
    ) == [
        "src/a.py:9: ty skips this statement, in second",
        "src/b.py:2: ty skips this statement, in first",
    ]

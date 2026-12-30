"""Exercise CI lane selection across real diffs and aggregate job outcomes."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ci_lane

sys.path.pop(0)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def git(root, *args) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def commit(root) -> str:
    git(root, "add", ".")
    git(root, "commit", "-qm", "Change")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch) -> tuple[Path, str]:
    git(tmp_path, "init", "-q")
    (tmp_path / "README.md").write_text("Initial\n")
    base = commit(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path, base


@pytest.mark.parametrize(
    "name,expected",
    [
        ("README.md", "docs"),
        ("AGENTS.md", "docs"),
        ("README-pypi.md", "full"),
        ("CHANGELOG.md", "full"),
        ("docs/CHANGELOG.md", "docs"),
        ("docs/deep/topic.md", "docs"),
        ("conformance/issue/spec.md", "docs"),
        ("src/README.md", "full"),
        ("src/a.py", "full"),
        ("tests/a.py", "full"),
        ("pyproject.toml", "full"),
        ("uv.lock", "full"),
        (".github/workflows/ci.yml", "full"),
        ("docs/example.py", "full"),
        ("docs/odd\nname.md", "docs"),
    ],
)
def test_complete_diff_classification(checkout, name, expected):
    root, base = checkout
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Changed\n")
    assert ci_lane.classify("pull_request", base, commit(root)) == expected


def test_the_package_description_is_a_build_input():
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text())["project"]
    assert project["readme"] in ci_lane.BUILD_INPUTS


WORKFLOWS = PROJECT_ROOT / ".github" / "workflows"

# The one form a platform matrix takes: the runners of a pull request, then
# those of every other event.
PLATFORMS = re.compile(
    r"\$\{\{ fromJSON\(github\.event_name == 'pull_request'"
    r" && '(?P<pull_request>[^']*)' \|\| '(?P<other>[^']*)'\) \}\}"
)


def workflow_text(name) -> str:
    """A workflow with its comments removed."""
    text = (WORKFLOWS / name).read_text()
    return re.sub(r"^\s*#.*\n", "", text, flags=re.MULTILINE)


def workflow_jobs() -> dict[str, str]:
    """Each job of ci.yml by its id, as text."""
    _, _, jobs = workflow_text("ci.yml").partition("\njobs:\n")
    parts = re.split(r"^  ([\w-]+):\n", jobs, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


@pytest.mark.parametrize("job", ["test", "install"])
def test_only_a_pull_request_leaves_macos_out(job):
    text = workflow_jobs()[job]
    [matrix] = re.findall(r"^      matrix:\n((?:        .*\n)+)", text, re.MULTILINE)
    axes = dict(line.strip().split(": ", 1) for line in matrix.splitlines())
    # No `include` or `exclude` adds or drops a platform behind the axes.
    assert set(axes) == {"os", "python-version"}
    assert json.loads(axes["python-version"]) == ["3.13", "3.14"]
    platforms = PLATFORMS.fullmatch(axes["os"])
    assert platforms is not None, axes["os"]
    assert json.loads(platforms["pull_request"]) == ["ubuntu-latest"]
    assert json.loads(platforms["other"]) == ["ubuntu-latest", "macos-latest"]
    # The lane alone decides whether the job runs.
    [condition] = re.findall(r"^    if: (.*)$", text, re.MULTILINE)
    assert condition == "needs.changes.outputs.lane == 'full'"


def test_macos_runs_the_suite_and_its_failure_counts():
    [condition] = re.findall(
        r"- name: Run tests\n +if: (.*)\n +run: uv run pytest ",
        workflow_jobs()["test"],
    )
    assert condition == (
        "env.BENCHMARK != 'true' && "
        "(matrix.os != 'ubuntu-latest' || matrix.python-version != '3.14')"
    )
    # It would report a failed job to `CI required` as a success.
    assert "continue-on-error" not in workflow_text("ci.yml")


def test_ci_runs_for_a_pull_request_a_dispatch_or_a_caller_only():
    # Another event would run macOS: `push` on a branch, or
    # `pull_request_target` for the pull request itself.
    _, _, rest = workflow_text("ci.yml").partition("\non:\n")
    triggers, _, _ = rest.partition("\npermissions:\n")
    assert re.findall(r"^  ([\w-]+):", triggers, re.MULTILINE) == [
        "pull_request",
        "workflow_dispatch",
        "workflow_call",
    ]


def test_no_other_job_chooses_its_runner():
    runners = {
        job: re.findall(r"^    runs-on: (.*)$", text, re.MULTILINE)
        for job, text in workflow_jobs().items()
    }
    matrixed = {job for job, named in runners.items() if named == ["${{ matrix.os }}"]}
    assert matrixed == {"test", "install"}
    assert all(
        named == ["ubuntu-latest"]
        for job, named in runners.items()
        if job not in matrixed
    )


def test_a_release_verifies_through_ci_and_only_ci_serves_pull_requests():
    assert "    uses: ./.github/workflows/ci.yml\n" in workflow_text("release.yml")
    for path in WORKFLOWS.iterdir():
        if path.name != "ci.yml":
            assert "pull_request" not in workflow_text(path.name), path.name


def test_earlier_code_change_is_not_hidden_by_latest_docs_commit(checkout):
    root, base = checkout
    (root / "code.py").write_text("x = 1\n")
    commit(root)
    (root / "README.md").write_text("Docs\n")
    assert ci_lane.classify("pull_request", base, commit(root)) == "full"


def test_rename_from_code_to_documentation_still_requires_full_ci(checkout):
    root, _ = checkout
    (root / "code.py").write_text("content\n")
    base = commit(root)
    (root / "code.py").rename(root / "example.md")
    assert ci_lane.classify("pull_request", base, commit(root)) == "full"


@pytest.mark.parametrize(
    "event", ["workflow_dispatch", "workflow_call", "push", "merge_group", ""]
)
def test_non_pr_invocations_always_run_full(checkout, event):
    root, base = checkout
    (root / "README.md").write_text("Docs\n")
    assert ci_lane.classify(event, base, commit(root)) == "full"


def test_empty_or_unavailable_diff_runs_full(checkout):
    _, base = checkout
    assert ci_lane.classify("pull_request", base, base) == "full"
    assert ci_lane.classify("pull_request", "", base) == "full"
    assert ci_lane.classify("pull_request", "missing", base) == "full"


def results(lane) -> dict[str, Any]:
    return {
        "changes": {"result": "success", "outputs": {"lane": lane}},
        "quality": {"result": "success"},
        **{
            name: {"result": "skipped" if lane == "docs" else "success"}
            for name in ("test", "build", "install", "minimum-git")
        },
    }


@pytest.mark.parametrize("lane", ["docs", "full"])
def test_valid_lane_succeeds(lane):
    ci_lane.require_success(results(lane))


@pytest.mark.parametrize("lane", ["docs", "full"])
@pytest.mark.parametrize(
    "job", ["changes", "quality", "test", "build", "install", "minimum-git"]
)
@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_failure_or_cancellation_always_fails(lane, job, outcome):
    jobs = results(lane)
    jobs[job]["result"] = outcome
    with pytest.raises(ValueError):
        ci_lane.require_success(jobs)


@pytest.mark.parametrize(
    "job", ["changes", "quality", "test", "build", "install", "minimum-git"]
)
def test_unexpected_skip_fails(job):
    jobs = results("full")
    jobs[job]["result"] = "skipped"
    with pytest.raises(ValueError):
        ci_lane.require_success(jobs)


@pytest.mark.parametrize("invalid", ["missing-job", "missing-lane", "unknown-lane"])
def test_incomplete_or_unknown_results_fail(invalid):
    jobs = results("docs")
    if invalid == "missing-job":
        del jobs["test"]
    elif invalid == "missing-lane":
        jobs["changes"]["outputs"] = {}
    else:
        jobs["changes"]["outputs"] = {"lane": "unknown"}
    with pytest.raises(ValueError):
        ci_lane.require_success(jobs)


def test_reusable_pr_caller_forces_full_verification(checkout):
    root, base = checkout
    (root / "README.md").write_text("Docs\n")
    assert (
        ci_lane.classify("pull_request", base, commit(root), force_full=True) == "full"
    )


def test_workflow_commands_accept_docs_skips_but_reject_them_for_mixed_changes(
    checkout, monkeypatch
):
    root, base = checkout
    script = str(Path(ci_lane.__file__).resolve())
    output = root / "workflow-output"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("PR_BASE_SHA", base)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("FORCE_FULL", "false")
    (root / "README.md").write_text("Documentation change\n")

    for lane in ("docs", "full"):
        if lane == "full":
            (root / "code.py").write_text("value = 1\n")
        monkeypatch.setenv("PR_HEAD_SHA", commit(root))
        subprocess.run([sys.executable, script, "classify"], check=True)
        name, emitted = output.read_text().strip().split("=")
        assert (name, emitted) == ("lane", lane)
        output.unlink()

        jobs = results("docs")
        jobs["changes"]["outputs"]["lane"] = emitted
        monkeypatch.setenv("RESULTS", json.dumps(jobs))
        aggregate = subprocess.run(
            [sys.executable, script, "require"], capture_output=True, text=True
        )
        if lane == "docs":
            assert aggregate.returncode == 0, aggregate.stderr
        else:
            assert aggregate.returncode != 0
            assert "must report success" in aggregate.stderr

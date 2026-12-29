from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from dashpot.sessions.integrate.registry import INTEGRATIONS
from factories import git, init_repository

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "refresh_tool.sh"

# Stands in for uv and, once "installed", for the tool's own ``dashpot``. It logs
# each command, and keeps the constraints the script removes when it exits.
FAKE_UV = """#!/usr/bin/env bash
set -eu
echo "uv $*" >>"$FAKE_LOG"
case "$1 $2" in
"tool dir") echo "$FAKE_TOOLS" ;;
"export --quiet")
    project=$4
    while [ "$1" != --output-file ]; do shift; done
    cat "$project/pyproject.toml" "$project/uv.lock" >"$2"
    ;;
"tool install")
    if [ -e "$FAKE_TOOLS/install-fails" ]; then exit 3; fi
    while [ "$1" != --constraints ]; do shift; done
    cp "$2" "$FAKE_TOOLS/constraints"
    mkdir -p "$FAKE_TOOLS/dashpot/bin"
    cp "$FAKE_TOOLS/dashpot-command" "$FAKE_TOOLS/dashpot/bin/dashpot"
    ;;
*) exit 9 ;;
esac
"""
FAKE_DASHPOT = """#!/usr/bin/env bash
echo "dashpot $*" >>"$FAKE_LOG"
if [ "$2" = "${FAKE_REFUSED:-}" ]; then exit 4; fi
"""


@dataclass(frozen=True, slots=True)
class Refresh:
    """A checkout holding the script, one commit behind its origin, and a fake uv."""

    checkout: Path
    installed: str
    published: str
    tools: Path
    log: Path
    env: dict[str, str]

    def run(
        self, *harnesses: str, script: Path | None = None, **env: str
    ) -> subprocess.CompletedProcess[str]:
        """Run the script for ``harnesses`` and return its completed process."""
        command = script or self.checkout / "scripts" / SCRIPT.name
        return subprocess.run(
            [str(command), *harnesses],
            capture_output=True,
            text=True,
            env={**self.env, **env},
        )

    def commands(self) -> list[str]:
        """The uv and dashpot commands run so far that change an installation."""
        if not self.log.exists():
            return []
        lines = self.log.read_text().splitlines()
        return [line for line in lines if line.startswith(("uv tool install", "dash"))]

    def record(self, direct_url: dict[str, object]) -> None:
        """Leave an installation whose ``direct_url.json`` says ``direct_url``."""
        packages = self.tools / "dashpot" / "lib" / "python3.14" / "site-packages"
        metadata = packages / "dashpot-0.1.0.dist-info"
        metadata.mkdir(parents=True)
        (metadata / "direct_url.json").write_text(
            json.dumps(direct_url, separators=(",", ":"))
        )

    def record_commit(self, commit: str) -> None:
        """Leave an installation of ``commit``, as uv records a Git revision."""
        self.record(
            {
                "url": f"file://{self.checkout}",
                "vcs_info": {"vcs": "git", "commit_id": commit},
            }
        )


def commit_release(root: Path, name: str) -> str:
    """Commit a project whose manifest and lockfile both name ``name``."""
    (root / "pyproject.toml").write_text(f"manifest {name}\n")
    (root / "uv.lock").write_text(f"lock {name}\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", f"Release {name}")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def refresh(tmp_path: Path) -> Refresh:
    origin = init_repository(tmp_path / "origin")
    (origin / "scripts").mkdir()
    shutil.copy(SCRIPT, origin / "scripts")
    installed = commit_release(origin, "one")
    checkout = tmp_path / "checkout"
    git(tmp_path, "clone", "-q", str(origin), str(checkout))
    published = commit_release(origin, "two")

    tools = tmp_path / "tools"
    commands = tmp_path / "commands"
    temporary = tmp_path / "temporary"
    for directory in (tools, commands, temporary):
        directory.mkdir()
    for path, text in (
        (commands / "uv", FAKE_UV),
        (tools / "dashpot-command", FAKE_DASHPOT),
    ):
        path.write_text(text)
        path.chmod(0o755)
    log = tmp_path / "log"
    env = {
        **os.environ,
        "PATH": f"{commands}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(temporary),
        "FAKE_TOOLS": str(tools),
        "FAKE_LOG": str(log),
    }
    return Refresh(checkout.resolve(), installed, published, tools, log, env)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("--installed",), "not --installed"),
        (("codex", "--remove"), "not --remove"),
        (("claude",), "not claude"),
    ],
)
def test_an_argument_that_names_no_harness_is_refused_before_any_step(
    refresh: Refresh, arguments: tuple[str, ...], message: str
) -> None:
    result = refresh.run(*arguments)

    assert result.returncode == 2
    assert message in result.stderr
    assert not refresh.log.exists()
    assert git(refresh.checkout, "rev-parse", "origin/main") == refresh.installed


def test_the_fetched_commit_is_installed_then_the_harnesses_refreshed(
    refresh: Refresh,
) -> None:
    refresh.record_commit(refresh.installed)
    (refresh.checkout / "uv.lock").write_text("uncommitted\n")

    result = refresh.run("claude-code", "codex")

    assert result.returncode == 0, result.stderr
    install, *integrate = refresh.commands()
    # Without --force, uv refuses to rerun an install that was cut short.
    assert install.startswith("uv tool install --force --reinstall --python 3.14 ")
    assert install.endswith(f" git+file://{refresh.checkout}@{refresh.published}")
    [export] = [
        line for line in refresh.log.read_text().splitlines() if "uv export" in line
    ]
    for option in ("--frozen", "--no-dev", "--no-emit-project"):
        assert option in export
    assert integrate == [
        "dashpot integrate claude-code codex",
        "dashpot integrate --status",
    ]
    assert (refresh.tools / "constraints").read_text() == "manifest two\nlock two\n"
    assert f"Installed commit: {refresh.installed}\n" in result.stdout
    assert f"New commit:       {refresh.published}\n" in result.stdout
    assert "Release two" in result.stdout
    assert "Release one" not in result.stdout
    for reminder in ("between Arcs", "/hooks", "restart the dashboard"):
        assert reminder in result.stdout
    assert list(Path(refresh.env["TMPDIR"]).iterdir()) == []


def test_no_named_harness_refreshes_every_integrated_one(refresh: Refresh) -> None:
    result = refresh.run()

    assert result.returncode == 0, result.stderr
    assert refresh.commands()[1:] == [
        "dashpot integrate --installed",
        "dashpot integrate --status",
    ]


def test_a_linked_worktree_installs_from_the_main_working_tree(
    refresh: Refresh, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    git(refresh.checkout, "worktree", "add", "-q", str(linked))

    result = refresh.run("codex", script=linked / "scripts" / SCRIPT.name)

    assert result.returncode == 0, result.stderr
    assert f"git+file://{refresh.checkout}@" in refresh.commands()[0]


def test_an_install_from_a_directory_reads_as_unknown(refresh: Refresh) -> None:
    refresh.record({"url": f"file://{refresh.checkout}", "dir_info": {}})

    result = refresh.run("codex")

    assert result.returncode == 0, result.stderr
    assert "Installed commit: unknown\n" in result.stdout
    assert "Release" not in result.stdout


def test_no_install_reads_as_unknown(refresh: Refresh) -> None:
    result = refresh.run("codex")

    assert result.returncode == 0, result.stderr
    assert "Installed commit: unknown\n" in result.stdout


def test_an_installed_commit_the_repository_lacks_does_not_stop_the_refresh(
    refresh: Refresh,
) -> None:
    refresh.record_commit("0" * 40)

    result = refresh.run("codex")

    assert result.returncode == 0, result.stderr
    assert "does not hold the installed commit" in result.stdout
    assert len(refresh.commands()) == 3


def test_an_installed_commit_ahead_of_the_new_one_is_said_to_contain_it(
    refresh: Refresh,
) -> None:
    git(refresh.checkout, "pull", "-q")
    git(refresh.checkout, "commit", "-q", "--allow-empty", "-m", "Unpublished")
    refresh.record_commit(git(refresh.checkout, "rev-parse", "HEAD"))

    result = refresh.run("codex")

    assert result.returncode == 0, result.stderr
    assert "already contains the new one" in result.stdout


def test_every_supported_harness_is_accepted(refresh: Refresh) -> None:
    result = refresh.run(*INTEGRATIONS)

    assert result.returncode == 0, result.stderr


def test_a_failed_install_leaves_the_harnesses_for_the_rerun(refresh: Refresh) -> None:
    failure = refresh.tools / "install-fails"
    failure.touch()

    failed = refresh.run("codex")

    assert failed.returncode == 3
    assert len(refresh.commands()) == 1
    assert list(Path(refresh.env["TMPDIR"]).iterdir()) == []

    failure.unlink()
    assert refresh.run("codex").returncode == 0
    assert refresh.commands()[2:] == [
        "dashpot integrate codex",
        "dashpot integrate --status",
    ]


@pytest.mark.parametrize("refused", ["codex", "--status"])
def test_a_failed_integrate_is_reported_and_a_rerun_repeats_every_step(
    refresh: Refresh, refused: str
) -> None:
    refresh.record_commit(refresh.published)

    failed = refresh.run("codex", FAKE_REFUSED=refused)

    assert failed.returncode == 4
    assert "its integrate command failed" in failed.stdout
    assert "/hooks" in failed.stdout
    first = refresh.commands()
    assert first[-1] == "dashpot integrate --status"

    rerun = refresh.run("codex")

    assert rerun.returncode == 0, rerun.stderr
    assert "already installed" in rerun.stdout
    install, *integrate = refresh.commands()[3:]
    assert install.startswith("uv tool install")
    assert integrate == first[1:]

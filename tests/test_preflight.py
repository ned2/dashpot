import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from dashpot import cli, preflight
from dashpot.cli import preflight as cli_preflight
from dashpot.core.commands import CommandError, CommandResult
from dashpot.preflight_probe import probe
from dashpot.project.settings import Settings
from helpers import written_text


@pytest.fixture(autouse=True)
def no_codex_configuration(tmp_path_factory, monkeypatch) -> None:
    """Keep the preflight from reading the Codex configuration of whoever runs it."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def observed(**changes) -> dict[str, Any]:
    return {
        "worktreeRoot": True,
        "gitDirectory": True,
        "uvCache": True,
        "preCommitCache": True,
        "remote": True,
        "ssh": None,
        "gitRemote": True,
        "authentication": True,
        "loginRenewalDue": False,
        **changes,
    }


def runner_for(
    document, calls, *, version="0.180.0", returncode=0
) -> Callable[..., CommandResult]:
    def run(args, cwd, timeout):
        calls.append((list(args), cwd, timeout))
        if args == ["codex", "--version"]:
            return CommandResult(list(args), 0, f"codex-cli {version}\n", "")
        return CommandResult(
            list(args), returncode, json.dumps(document), "SECRET-STDERR"
        )

    return run


def test_profile_is_checked_inside_the_sandbox_with_the_resolved_repository_paths(
    tmp_path, monkeypatch
):
    root = repository(tmp_path)
    calls = []
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    pool = tmp_path / "configured-pool"
    report = preflight.check_codex_profile(
        root,
        "operator-arc",
        runner=runner_for(observed(), calls),
        settings=Settings(worktree_root=pool),
        environ={},
    )
    assert report.passed
    assert report.worktree_root == str(pool)
    assert report.git_directory == str(root / ".git")
    args, cwd, timeout = calls[1]
    assert args[:5] == ["codex", "sandbox", "--profile", "operator-arc", "--"]
    assert args[5:8] == [sys.executable, "-I", "-S"]
    assert args[-4:] == [str(pool), str(root / ".git"), "origin", "10"]
    assert cwd == root and timeout > 10
    assert next(c.status for c in report.checks if c.name == "ssh") == "skipped"
    assert any("resumed thread" in limit for limit in report.limits)
    assert any("helper binaries" in limit for limit in report.limits)


def test_all_capability_failures_have_remedies_and_no_credential_output(
    tmp_path, monkeypatch
):
    root = repository(tmp_path)
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    response = observed(
        worktreeRoot=False,
        gitDirectory=False,
        uvCache=False,
        preCommitCache=False,
        ssh=False,
        gitRemote=False,
        authentication=False,
    )
    report = preflight.check_codex_profile(
        root, "arc", runner=runner_for(response, []), settings=Settings(), environ={}
    )
    assert not report.passed
    failed = [c for c in report.checks if c.status == "failed"]
    assert {c.name for c in failed} == {
        "worktree-root",
        "git-directory",
        "uv-cache",
        "pre-commit-cache",
        "ssh",
        "git-remote",
        "authentication",
    }
    assert all(c.remedy for c in failed)
    assert "SECRET" not in json.dumps(report.model_dump())
    assert "SECRET" not in "\n".join(preflight.describe_preflight(report))


@pytest.mark.parametrize(
    "response",
    [
        observed(extra="SECRET"),
        observed(uvCache="true"),
        observed(gitRemote=None),
        observed(remote=False, gitRemote=None, ssh=True),
        observed(remote=False, gitRemote=True),
        observed(authentication=None, loginRenewalDue=None),
        {},
        None,
    ],
)
def test_malformed_probe_output_never_looks_like_a_passing_preflight(
    tmp_path, monkeypatch, response
):
    root = repository(tmp_path)
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    report = preflight.check_codex_profile(
        root, "arc", runner=runner_for(response, []), settings=Settings(), environ={}
    )
    assert not report.passed
    assert report.checks[-1].name == "sandbox-probes"
    assert "SECRET" not in report.model_dump_json()


@pytest.mark.parametrize(
    "version,system",
    [("0.166.0", "Linux"), ("0.180.1", "Linux"), ("0.180.0", "Darwin")],
)
def test_unqualified_releases_and_platforms_never_run_the_sandbox(
    tmp_path, monkeypatch, version, system
):
    root = repository(tmp_path)
    calls = []
    monkeypatch.setattr(preflight.platform, "system", lambda: system)
    report = preflight.check_codex_profile(
        root,
        "arc",
        runner=runner_for(observed(), calls, version=version),
        settings=Settings(),
        environ={},
    )
    assert not report.passed
    assert len(calls) == 1
    assert report.checks[0].name == "qualification"


@pytest.mark.parametrize(
    "failure",
    [
        CommandError("SECRET timeout", code="command-timed-out"),
        FileNotFoundError("SECRET"),
    ],
)
def test_a_failed_sandbox_launch_is_reported_without_its_raw_error(
    tmp_path, monkeypatch, failure
):
    root = repository(tmp_path)
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")

    def run(args, cwd, timeout):
        if args == ["codex", "--version"]:
            return CommandResult(list(args), 0, "codex-cli 0.180.0", "")
        raise failure

    report = preflight.check_codex_profile(
        root, "arc", runner=run, settings=Settings(), environ={}
    )
    assert not report.passed
    assert report.checks[-1].name == "sandbox-probes"
    assert "SECRET" not in report.model_dump_json()


def test_root_precedence_matches_worktree_creation(tmp_path, monkeypatch):
    root = repository(tmp_path)
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    configured, environment, explicit = (
        tmp_path / p for p in ("setting", "environment", "explicit")
    )
    for option, env, expected in [
        (None, {}, configured),
        (None, {"DASHPOT_WORKTREE_ROOT": str(environment)}, environment),
        (explicit, {"DASHPOT_WORKTREE_ROOT": str(environment)}, explicit),
    ]:
        report = preflight.check_codex_profile(
            root,
            "arc",
            worktree_root_option=option,
            settings=Settings(worktree_root=configured),
            environ=env,
            runner=runner_for(observed(), []),
        )
        assert report.worktree_root == str(expected)


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("passed", [False, True])
def test_cli_reports_all_checks_and_uses_nonzero_status_on_failure(
    tmp_path, monkeypatch, capsys, json_output, passed
):
    report = preflight.CodexPreflight(
        profile="arc",
        version="0.180.0",
        worktree_root=str(tmp_path),
        git_directory=str(tmp_path / ".git"),
        remote="origin",
        checks=[
            preflight.PreflightCheck(
                name="authentication",
                status="passed" if passed else "failed",
                detail="Credential status only.",
                remedy=None if passed else "Provide approved authentication.",
            )
        ],
    )

    def check(current, profile, **kwargs):
        assert profile == "arc"
        return report

    monkeypatch.setattr(cli_preflight, "check_codex_profile", check)
    args = ["preflight", "codex", "--profile", "arc"] + (
        ["--json"] if json_output else []
    )
    assert cli.main(args) == (0 if passed else 2)
    output = capsys.readouterr()
    assert output.err == ""
    if json_output:
        document = json.loads(output.out)
        assert document["passed"] is passed
        assert document["checks"][0]["status"] == ("passed" if passed else "failed")
    else:
        assert "authentication" in output.out
        if not passed:
            assert "Provide approved authentication" in output.out


# A user's configuration whose own permissions profile holds a deny rule.
OWN = """default_permissions = "mine"
model = "SECRET-MODEL"

[permissions.mine.filesystem]
"/SECRET-PATH" = "deny"
"""


def warnings_for(
    tmp_path, monkeypatch, config: str | None, profile: str | None, *, selected="arc"
) -> list[preflight.PreflightWarning]:
    """What the preflight warns of, over two configuration files in a Codex home."""
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    for name, text in (("config", config), ("arc.config", profile)):
        if text is not None:
            (codex_home / f"{name}.toml").write_text(text)
    report = preflight.check_codex_profile(
        repository(tmp_path),
        selected,
        runner=runner_for(observed(), []),
        settings=Settings(),
        environ={"CODEX_HOME": str(codex_home)},
    )
    assert report.passed
    return list(report.warnings)


@pytest.mark.parametrize(
    "config,profile",
    [
        pytest.param(OWN, None, id="no-profile-file"),
        pytest.param(None, None, id="no-files"),
        pytest.param(OWN, "[shell_environment_policy.set]\n", id="inherits-the-users"),
        pytest.param(
            '[permissions.mine]\n[permissions.mine.filesystem]\n":root" = "read"\n',
            'default_permissions = "arc"\n[permissions.arc]\n',
            id="user-sets-no-default",
        ),
        pytest.param(OWN, 'default_permissions = "mine"\n', id="is-the-users"),
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc]\nextends = "mine"\n',
            id="extends-the-users",
        ),
        pytest.param(
            OWN + '[permissions.middle]\nextends = "mine"\n',
            'default_permissions = "arc"\n[permissions.arc]\nextends = "outer"\n'
            '[permissions.outer]\nextends = "middle"\n',
            id="extends-it-through-both-files",
        ),
        pytest.param(
            OWN + '[permissions.arc]\nextends = "mine"\n',
            'default_permissions = "arc"\n[permissions.arc.network]\nenabled = true\n',
            id="the-users-file-holds-the-extends",
        ),
        pytest.param(
            'default_permissions = ":workspace"\n',
            'default_permissions = "arc"\n[permissions.arc]\n',
            id="users-default-is-built-in",
        ),
        pytest.param(
            'default_permissions = ":workspace"\n',
            'sandbox_mode = "danger-full-access"\n',
            id="legacy-sandbox-over-a-built-in",
        ),
        pytest.param(
            'sandbox_mode = "read-only"\n' + OWN,
            "[shell_environment_policy.set]\n",
            id="only-the-users-file-sets-a-sandbox-mode",
        ),
        pytest.param(
            OWN,
            'sandbox_mode = "workspace-write"\ndefault_permissions = "mine"\n',
            id="sets-both-keys-and-is-the-users",
        ),
        pytest.param(
            OWN,
            'sandbox_mode = "workspace-write"\ndefault_permissions = "arc"\n'
            '[permissions.arc]\nextends = "mine"\n',
            id="sets-both-keys-and-extends-the-users",
        ),
    ],
)
def test_a_launch_that_keeps_the_users_permissions_profile_has_no_warning(
    tmp_path, monkeypatch, config, profile
):
    assert warnings_for(tmp_path, monkeypatch, config, profile) == []


@pytest.mark.parametrize(
    "config,profile,selected",
    [
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc.filesystem]\n'
            '"/SECRET-GRANT" = "write"\n',
            "arc",
            id="replaces-it",
        ),
        pytest.param(
            OWN + '[permissions.arc]\nextends = "mine"\n[permissions.other]\n',
            'default_permissions = "arc"\n[permissions.arc]\nextends = "other"\n',
            "arc",
            id="the-profile-files-extends-wins",
        ),
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc]\nextends = ":workspace"\n',
            "arc",
            id="extends-only-a-built-in",
        ),
        pytest.param(
            OWN,
            'default_permissions = ":danger-full-access"\n',
            ":danger-full-access",
            id="is-a-built-in",
        ),
        pytest.param(
            OWN,
            'sandbox_mode = "read-only"\ndefault_permissions = "arc"\n'
            "[permissions.arc]\n",
            "arc",
            id="sets-both-keys-and-replaces-it",
        ),
    ],
)
def test_a_launch_that_drops_the_users_permissions_profile_warns_by_name(
    tmp_path, monkeypatch, config, profile, selected
):
    (warning,) = warnings_for(tmp_path, monkeypatch, config, profile)
    assert warning.name == "permissions-profile"
    assert f"{selected!r}, which does not extend 'mine'" in warning.detail
    assert "extends 'mine'" in warning.remedy
    assert "SECRET" not in warning.model_dump_json()


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_a_sandbox_mode_alone_drops_the_users_permissions_profile_and_is_not_named(
    tmp_path, monkeypatch, mode
):
    (warning,) = warnings_for(
        tmp_path, monkeypatch, OWN, f'sandbox_mode = "{mode}"\n[permissions.arc]\n'
    )
    assert warning.name == "permissions-profile"
    assert "selects Codex's legacy sandbox" in warning.detail
    assert "The rules of 'mine'" in warning.detail
    assert "default_permissions to 'mine'" in warning.remedy
    shown = warning.model_dump_json()
    assert mode not in shown
    assert "SECRET" not in shown


@pytest.mark.parametrize(
    "profile",
    [
        pytest.param("", id="sandbox-mode-alone"),
        pytest.param(
            'default_permissions = "arc"\n[permissions.arc]\n', id="both-keys"
        ),
    ],
)
def test_a_users_sandbox_mode_that_the_profile_file_replaces_does_not_silence_the_warning(
    tmp_path, monkeypatch, profile
):
    # Codex refuses this value only where nothing replaces it.
    config = 'sandbox_mode = "SECRET-MODE"\n' + OWN
    (warning,) = warnings_for(
        tmp_path, monkeypatch, config, 'sandbox_mode = "read-only"\n' + profile
    )
    assert "The rules of 'mine'" in warning.detail
    assert "SECRET" not in warning.model_dump_json()


@pytest.mark.parametrize(
    "config,profile",
    [
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc]\nextends = "b"\n'
            '[permissions.b]\nextends = "arc"\n',
            id="cycle",
        ),
        pytest.param(OWN, 'default_permissions = "arc"\n', id="undefined-profile"),
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc]\nextends = "corporate"\n',
            id="undefined-parent",
        ),
        pytest.param(
            OWN,
            'default_permissions = "arc"\n[permissions.arc]\n'
            'extends = ":danger-full-access"\n',
            id="extends-a-built-in-codex-does-not-let-it",
        ),
        pytest.param(OWN, 'default_permissions = ":nope"\n', id="unknown-built-in"),
        pytest.param(OWN, "x = " + "[" * 100_000, id="nested-too-deep"),
        pytest.param(OWN, "default_permissions = \n", id="not-toml"),
        pytest.param(OWN, "default_permissions = 1\n", id="not-a-name"),
        pytest.param(OWN, 'sandbox_mode = "nope"\n', id="unknown-sandbox-mode"),
        pytest.param(OWN, "sandbox_mode = []\n", id="not-a-sandbox-mode"),
        pytest.param(
            OWN,
            'default_permissions = "arc"\npermissions.arc = 1\n',
            id="not-a-profile-table",
        ),
        pytest.param(
            "SECRET", 'default_permissions = "arc"\n[permissions.arc]\n', id="user-file"
        ),
    ],
)
def test_no_warning_is_guessed_where_the_two_files_do_not_settle_it(
    tmp_path, monkeypatch, config, profile
):
    assert warnings_for(tmp_path, monkeypatch, config, profile) == []


def test_a_profile_name_codex_refuses_reads_no_file(tmp_path, monkeypatch):
    (tmp_path / "outside.config.toml").write_text(
        'default_permissions = "arc"\n[permissions.arc]\n'
    )
    assert warnings_for(tmp_path, monkeypatch, OWN, None, selected="../outside") == []


def test_a_relative_codex_home_starts_at_the_checkout_codex_runs_in(
    tmp_path, monkeypatch
):
    root = repository(tmp_path)
    (root / "home").mkdir()
    (root / "home" / "config.toml").write_text(OWN)
    (root / "home" / "arc.config.toml").write_text(
        'default_permissions = "arc"\n[permissions.arc]\n'
    )
    (root / "nested").mkdir()
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    report = preflight.check_codex_profile(
        root / "nested",
        "arc",
        runner=runner_for(observed(), []),
        settings=Settings(),
        environ={"CODEX_HOME": "home"},
    )
    assert [warning.name for warning in report.warnings] == ["permissions-profile"]


def test_an_unqualified_release_is_not_judged_by_the_qualified_ones_rules(
    tmp_path, monkeypatch
):
    codex_home = tmp_path / "home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(OWN)
    (codex_home / "arc.config.toml").write_text(
        'default_permissions = "arc"\n[permissions.arc]\n'
    )
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    report = preflight.check_codex_profile(
        repository(tmp_path),
        "arc",
        runner=runner_for(observed(), [], version="0.181.0"),
        settings=Settings(),
        environ={"CODEX_HOME": str(codex_home)},
    )
    assert report.warnings == ()


# A quoted key can hold an escape sequence, which must not reach a terminal.
REPLACES = (
    'default_permissions = "arc\\u001b[2J"\n'
    '[permissions."arc\\u001b[2J".filesystem]\n"/SECRET-GRANT" = "write"\n'
)


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("passed", [False, True])
@pytest.mark.parametrize(
    "profile,shown",
    [
        pytest.param(
            REPLACES, "'arc\\x1b[2J', which does not extend 'mine'", id="replaces-it"
        ),
        pytest.param(
            'sandbox_mode = "danger-full-access"\n',
            "legacy sandbox, since the profile file sets sandbox_mode",
            id="legacy-sandbox",
        ),
    ],
)
def test_a_warning_is_reported_by_name_only_and_leaves_the_exit_status_alone(
    tmp_path, monkeypatch, capsys, json_output, passed, profile, shown
):
    codex_home, state = tmp_path / "home", tmp_path / "state"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(OWN)
    (codex_home / "arc.config.toml").write_text(profile)
    # The real runner starts this stand-in for Codex, so that the Event Log
    # records its commands.
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    response = json.dumps(observed(authentication=passed))
    executable(
        bin_directory / "codex",
        "import sys\n"
        f"print('codex-cli 0.180.0' if sys.argv[1] == '--version' else {response!r})",
    )
    (bin_directory / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_directory), prepend=os.pathsep)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("DASHPOT_EVENT_LEVEL", "full")
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    monkeypatch.chdir(repository(tmp_path))

    args = ["preflight", "codex", "--profile", "arc"]
    assert cli.main([*args, "--json"] if json_output else args) == (0 if passed else 2)

    captured = capsys.readouterr()
    output = captured.out
    if json_output:
        (warning,) = json.loads(output)["warnings"]
        assert warning["name"] == "permissions-profile"
        assert shown in warning["detail"]
        assert warning["remedy"]
    else:
        assert "warning: permissions-profile: " in output
        assert shown in output
    assert "\x1b" not in output
    for value in ("SECRET", "danger-full-access"):
        assert value not in output + captured.err
    recorded = written_text(state / "dashpot" / "events")
    assert "codex" in recorded
    for value in (
        *("SECRET", "mine", "permissions-profile", "does not extend"),
        *("danger-full-access", "sandbox_mode"),
    ):
        assert value not in recorded


def executable(path, code) -> None:
    path.write_text(f"#!{sys.executable}\n{code}\n")
    path.chmod(0o755)


# What ``gh auth status --json hosts`` answered at 2.108.0 for a made-up login
# that expired, less its times; ``SECRET`` marks what must not leave the probe.
EXPIRED = {
    "state": "error",
    "error": "HTTP 401: Bad credentials (https://api.github.com/)",
    "active": True,
    "host": "github.com",
    "login": "SECRET-LOGIN",
    "tokenSource": "/SECRET-SOURCE/hosts.yml",
    "gitProtocol": "https",
    "refreshable": True,
}
WORKING = {
    **{key: EXPIRED[key] for key in EXPIRED if key not in ("error", "refreshable")},
    "state": "success",
    "scopes": "SECRET-SCOPES",
}
REJECTED = {key: EXPIRED[key] for key in EXPIRED if key != "refreshable"}
# The same for a token from the environment, which ``gh`` words differently.
TOKEN_REJECTED = {
    **REJECTED,
    "error": 'non-200 OK status code: 401 Unauthorized body: "Bad credentials"',
    "login": "",
    "tokenSource": "GH_TOKEN",
}
OFFLINE = {**REJECTED, "error": 'Get "https://api.github.com/": dial tcp: refused'}


def expires(account, *, login, renewal=90 * 24 * 3600) -> dict[str, Any]:
    """The account with its login and its renewal expiring in so many seconds."""
    now = datetime.now(UTC)
    return {
        **account,
        "refreshable": True,
        "tokenExpiresAt": f"{now + timedelta(seconds=login):%Y-%m-%dT%H:%M:%SZ}",
        "refreshTokenExpiresAt": f"{now + timedelta(seconds=renewal):%Y-%m-%dT%H:%M:%SZ}",
    }


def fake_tools(
    tmp_path: Path,
    monkeypatch,
    answer,
    *,
    flags=("--no-refresh", "--active", "--json"),
    url,
    used=None,
) -> Path:
    """Put a ``git`` and a ``gh`` with those flags on PATH; the log they write is returned.

    ``used`` is the URL Git reads the remote ``url`` from, where they differ.
    """
    binaries = tmp_path / "bin"
    binaries.mkdir()
    log = tmp_path / "commands.log"
    log.touch()
    record = (
        f"import sys\nopen({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
    )
    executable(
        binaries / "git",
        record
        + f'if sys.argv[1] == "remote": print({url!r})\n'
        + f'if "--get-url" in sys.argv: print({used or url!r})\nsys.exit(0)',
    )
    text = answer if isinstance(answer, str) else json.dumps(answer)
    executable(
        binaries / "gh",
        record
        + f"flags = {flags!r}\n"
        + 'if "--help" in sys.argv: print("FLAGS", *flags); sys.exit(0)\n'
        + "unknown = [arg for arg in sys.argv if arg.startswith('--') and arg not in flags]\n"
        + 'if unknown: print("unknown flag:", unknown[0], file=sys.stderr); sys.exit(1)\n'
        + f"print({text!r})",
    )
    executable(binaries / "ssh", "import sys; sys.exit(0)")
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.defpath)
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    return log


HTTPS = "https://example.invalid/repository"
SSH = "git@example.invalid:repository"


@pytest.mark.parametrize(
    "accounts,works,due",
    [
        pytest.param([WORKING], True, False, id="working"),
        pytest.param(
            [partial(expires, WORKING, login=3600)], True, False, id="renewable"
        ),
        # ``gh`` renews from 600 s before the expiry, and Git may ask at any
        # point of the 5 s it is given here.
        pytest.param(
            [partial(expires, WORKING, login=603)], True, True, id="due-in-time"
        ),
        pytest.param(
            [partial(expires, WORKING, login=630)], True, False, id="due-later"
        ),
        pytest.param([{**WORKING, "refreshable": True}], True, True, id="no-expiry"),
        pytest.param(
            [partial(expires, EXPIRED, login=-3600)], None, True, id="expired"
        ),
        pytest.param(
            [partial(expires, EXPIRED, login=-3600, renewal=-60)],
            False,
            True,
            id="past-renewal",
        ),
        pytest.param([REJECTED], False, False, id="rejected"),
        pytest.param([TOKEN_REJECTED], False, False, id="token-rejected"),
        pytest.param(
            [partial(expires, EXPIRED, login=3600)], False, False, id="revoked"
        ),
        pytest.param([OFFLINE], None, False, id="offline"),
        pytest.param([{**OFFLINE, "state": "timeout"}], None, False, id="timeout"),
        pytest.param([WORKING, OFFLINE], None, False, id="one-out-of-reach"),
        pytest.param([OFFLINE, REJECTED], False, False, id="one-rejected"),
    ],
)
def test_a_login_is_judged_without_renewing_it(
    tmp_path, monkeypatch, accounts, works, due
):
    # An expiry is worked out here, since a long suite outlives one worked out
    # when the tests were collected.
    current = [each() if callable(each) else each for each in accounts]
    answer = {"hosts": {f"host-{n}": [each] for n, each in enumerate(current)}}
    log = fake_tools(tmp_path, monkeypatch, answer, url=HTTPS)

    result = probe(str(tmp_path), str(tmp_path), "origin", 5)

    assert (result["authentication"], result["loginRenewalDue"]) == (works, due)
    commands = log.read_text().splitlines()
    assert [each for each in commands if each.startswith("auth")] == [
        "auth status --help",
        "auth status --no-refresh --active --json hosts",
    ]
    # Git would ask ``gh`` for the login over HTTPS, and could renew it.
    assert (f"ls-remote -- {HTTPS}" in commands) is not due
    assert result["gitRemote"] is (None if due else True)


@pytest.mark.parametrize(
    "url,used,held",
    [
        (SSH, SSH, False),
        ("/srv/repository.git", "/srv/repository.git", False),
        ("http://example.invalid/repository", None, True),
        # Pushed over SSH and read over HTTPS, by ``insteadOf`` settings.
        (SSH, HTTPS, True),
    ],
)
def test_a_due_renewal_holds_only_a_remote_that_gh_may_be_asked_for(
    tmp_path, monkeypatch, url, used, held
):
    answer = {"hosts": {"github.com": [expires(EXPIRED, login=-3600)]}}
    log = fake_tools(tmp_path, monkeypatch, answer, url=url, used=used)

    result = probe(str(tmp_path), str(tmp_path), "origin", 5)

    assert result["loginRenewalDue"] is True
    assert result["gitRemote"] is (None if held else True)
    assert (f"ls-remote -- {url}" in log.read_text().splitlines()) is not held


def test_git_says_a_remote_pushed_over_ssh_is_read_over_https(tmp_path, monkeypatch):
    # Real Git, whose rewriting the hold relies on; ``ls-remote`` itself
    # would reach the network, and the hold keeps it from running.
    root = repository(tmp_path)
    for setting in (
        ["remote.origin.url", HTTPS],
        ["url.git@example.invalid:.pushInsteadOf", "https://example.invalid/"],
        ["url.https://example.invalid/.insteadOf", "git@example.invalid:"],
    ):
        subprocess.run(["git", "-C", str(root), "config", *setting], check=True)
    binaries = tmp_path / "bin"
    binaries.mkdir()
    executable(binaries / "gh", "import sys; sys.exit(1)")
    executable(binaries / "ssh", "import sys; sys.exit(0)")
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.chdir(root)

    result = probe(str(tmp_path), str(tmp_path), "origin", 5)

    assert (result["ssh"], result["gitRemote"]) == (True, None)


def test_no_login_at_all_is_a_failure(tmp_path, monkeypatch):
    fake_tools(tmp_path, monkeypatch, {"hosts": {}}, url=HTTPS)
    result = probe(str(tmp_path), str(tmp_path), "origin", 5)
    assert (result["authentication"], result["gitRemote"]) == (False, True)


@pytest.mark.parametrize(
    "flags,account,works",
    [
        # 2.81.0 to 2.102.1: no renewal, so nothing is ever due.
        (("--active", "--json"), WORKING, True),
        (("--active", "--json"), REJECTED, False),
        (("--active", "--json"), OFFLINE, None),
        # Before 2.81.0 there is no JSON, and an exit status alone would call
        # a login signed out when the network is down.
        (("--active",), WORKING, None),
    ],
)
def test_a_gh_that_never_renews_is_still_answered_for(
    tmp_path, monkeypatch, flags, account, works
):
    answer = {"hosts": {"github.com": [account]}}
    log = fake_tools(tmp_path, monkeypatch, answer, flags=flags, url=HTTPS)

    result = probe(str(tmp_path), str(tmp_path), "origin", 5)

    assert (result["authentication"], result["loginRenewalDue"]) == (works, False)
    assert "--no-refresh" not in log.read_text()
    assert result["gitRemote"] is True


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "not JSON",
        "[]",
        '{"hosts": null}',
        '{"hosts": {"github.com": [{}]}}',
        json.dumps({"hosts": {"h": [{**EXPIRED, "tokenExpiresAt": "SECRET"}]}}),
    ],
)
def test_an_answer_that_cannot_be_read_is_never_a_verdict(
    tmp_path, monkeypatch, answer
):
    fake_tools(tmp_path, monkeypatch, answer, url=HTTPS)
    result = probe(str(tmp_path), str(tmp_path), "origin", 5)
    assert (result["authentication"], result["gitRemote"]) == (None, None)


@pytest.mark.parametrize(
    "code,timeout",
    [
        pytest.param("sys.exit(1)", 5, id="no-help"),
        pytest.param(
            'print("--no-refresh") if "--help" in sys.argv else sys.exit(1)',
            5,
            id="help-then-failure",
        ),
        pytest.param(
            'print("--no-refresh") if "--help" in sys.argv else time.sleep(60)',
            1,
            id="help-then-hang",
        ),
    ],
)
def test_a_gh_that_gives_no_answer_leaves_a_renewal_possible(
    tmp_path, monkeypatch, code, timeout
):
    log = fake_tools(tmp_path, monkeypatch, {}, url=HTTPS)
    executable(tmp_path / "bin" / "gh", f"import sys, time\n{code}")
    result = probe(str(tmp_path), str(tmp_path), "origin", timeout)
    assert (result["authentication"], result["gitRemote"]) == (None, None)
    assert f"ls-remote -- {HTTPS}" not in log.read_text()


def test_a_missing_gh_fails_and_git_is_not_left_to_find_one(tmp_path, monkeypatch):
    fake_tools(tmp_path, monkeypatch, {}, url=HTTPS)
    (tmp_path / "bin" / "gh").unlink()
    # A ``gh`` of the machine's own must not be found instead.
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    result = probe(str(tmp_path), str(tmp_path), "origin", 5)
    assert (result["authentication"], result["gitRemote"]) == (False, None)


@pytest.mark.parametrize("rejected", [False, True])
def test_an_unknown_login_neither_passes_nor_reads_as_signed_out(
    tmp_path, monkeypatch, rejected
):
    root = repository(tmp_path)
    monkeypatch.setattr(preflight.platform, "system", lambda: "Linux")
    response = observed(
        authentication=None, gitRemote=None, loginRenewalDue=True, uvCache=not rejected
    )
    report = preflight.check_codex_profile(
        root, "arc", runner=runner_for(response, []), settings=Settings(), environ={}
    )

    assert not report.passed
    unknown = {c.name: c for c in report.checks if c.status == "unknown"}
    assert set(unknown) == {"git-remote", "authentication"}
    for check in unknown.values():
        assert check.remedy is not None
        assert "Run `gh auth status` in your own terminal" in check.remedy
    lines = preflight.describe_preflight(report)
    outcome = "failed" if rejected else "not confirmed"
    assert lines[0] == f"Codex profile arc: {outcome}"
    assert any(line.startswith("unknown: authentication: ") for line in lines)
    assert not any(line.startswith("failed: authentication") for line in lines)


def test_probe_script_discards_authentication_output_with_stateless_tools(
    tmp_path,
):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    executable(
        binaries / "git",
        'import sys\nif sys.argv[1] == "remote": print("https://example.invalid/repository")\nsys.exit(0)',
    )
    executable(
        binaries / "gh",
        "import sys\n"
        + 'if "--help" in sys.argv: print("--no-refresh"); sys.exit(0)\n'
        + f"print({json.dumps({'hosts': {'h': [{**REJECTED, 'token': 'SECRET'}]}})!r})\n"
        + 'print("SECRET-CREDENTIAL", file=sys.stderr)',
    )
    environment = {
        "PATH": str(binaries) + os.pathsep + os.defpath,
        "UV_CACHE_DIR": str(cache),
        "PRE_COMMIT_HOME": str(cache),
    }
    before = set(tmp_path.rglob("*"))
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(Path(preflight.__file__).with_name("preflight_probe.py")),
            str(tmp_path),
            str(tmp_path),
            "origin",
            "2",
        ],
        capture_output=True,
        text=True,
        check=True,
        env=environment,
    )
    assert "SECRET" not in result.stdout + result.stderr
    document = json.loads(result.stdout)
    assert document["ssh"] is None
    assert document["gitRemote"] is True
    assert document["authentication"] is False
    assert document["uvCache"] is True
    assert set(tmp_path.rglob("*")) == before


def test_probe_honors_the_operator_ssh_command_and_collects_other_failures(
    tmp_path, monkeypatch
):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    executable(
        binaries / "git",
        'import sys\nif sys.argv[1] == "remote": print("ssh://git@example.invalid:2222/repository")\nsys.exit(0 if sys.argv[1] == "remote" else 1)',
    )
    executable(binaries / "gh", "print('{\"hosts\": {}}')")
    executable(
        binaries / "ssh",
        'import sys\nassert sys.argv[1:3] == ["-F", "operator-config"]\nassert sys.argv[-3:] == ["-p", "2222", "git@example.invalid"]\nsys.exit(0)',
    )
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.defpath)
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -F operator-config")
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    monkeypatch.setenv("PRE_COMMIT_HOME", "relative/cache")
    result = probe(str(tmp_path), str(tmp_path / "missing"), "origin", 2)
    assert result["ssh"] is True
    assert result["gitDirectory"] is False
    assert result["gitRemote"] is False
    assert result["authentication"] is False
    assert result["uvCache"] is False
    assert result["preCommitCache"] is False


def test_ssh_command_uses_the_same_shell_expansion_as_git(tmp_path, monkeypatch):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    executable(
        binaries / "git",
        'import sys\nif sys.argv[1] == "remote": print("git@example.invalid:repository")\nsys.exit(0)',
    )
    executable(binaries / "gh", "import sys; sys.exit(0)")
    executable(
        binaries / "ssh",
        'import os,sys\nassert sys.argv[1:3] == ["-F", os.path.join(os.environ["HOME"],"approved config")]\nsys.exit(0)',
    )
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.defpath)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_SSH_COMMAND", 'ssh -F "$HOME/approved config"')
    assert probe(str(tmp_path), str(tmp_path), "origin", 2)["ssh"] is True


@pytest.mark.skipif(
    shutil.which("ssh") is None, reason="requires OpenSSH configuration parsing"
)
def test_operator_ssh_configuration_can_have_disclosed_side_effects(
    tmp_path, monkeypatch
):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    executable(
        binaries / "git",
        'import sys\nif sys.argv[1] == "remote": print("git@example.invalid:repository")\nsys.exit(0)',
    )
    executable(binaries / "gh", "import sys; sys.exit(0)")
    marker = tmp_path / "operator-side-effect"
    config = tmp_path / "ssh-config"
    config.write_text(
        f'Host *\n HostName example.invalid\nMatch exec "touch {marker}"\n BatchMode yes\n'
    )
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -F " + shlex.quote(str(config)))
    assert probe(str(tmp_path), str(tmp_path), "origin", 2)["ssh"] is True
    assert marker.exists()
    assert any("update their own state" in limit for limit in preflight.LIMITS)


@pytest.mark.skipif(
    sys.platform != "linux", reason="qualified Linux process-group cleanup and /proc"
)
@pytest.mark.parametrize("interrupt", [False, True])
def test_timeout_and_outer_interruption_stop_the_active_command_and_its_helper(
    tmp_path, interrupt
):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    marker = tmp_path / "helper-pids.json"
    helper = (
        "import json,os,signal,time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f'Path({str(marker.with_suffix(".tmp"))!r}).write_text(json.dumps({{"child":os.getpid(),"leader":os.getppid()}})); '
        f"Path({str(marker.with_suffix('.tmp'))!r}).replace({str(marker)!r}); "
        "time.sleep(60)"
    )
    executable(
        binaries / "git",
        'import sys\nif sys.argv[1] == "remote": print("https://example.invalid/repository")\nsys.exit(0)',
    )
    executable(
        binaries / "gh",
        f'import subprocess,sys,time\nsubprocess.Popen([sys.executable,"-c",{helper!r}])\ntime.sleep(60)',
    )
    environment = {"PATH": str(binaries) + os.pathsep + os.defpath}
    args = [
        sys.executable,
        "-I",
        "-S",
        str(Path(preflight.__file__).with_name("preflight_probe.py")),
        str(tmp_path),
        str(tmp_path),
        "origin",
        "10" if interrupt else "1",
    ]
    process = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment
    )
    pids = {}
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists()
        pids = json.loads(marker.read_text())
        if interrupt:
            process.terminate()
        stdout, stderr = process.communicate(timeout=5)
        assert stderr == ""
        if interrupt:
            assert process.returncode == 128 + signal.SIGTERM
        else:
            assert process.returncode == 0
            document = json.loads(stdout)
            # A ``gh`` that never answered says nothing of the login, and Git
            # is not left to start one that might renew it.
            assert document["authentication"] is None
            assert document["gitRemote"] is None
        for pid in pids.values():
            stat = Path(f"/proc/{pid}/stat")
            assert not stat.exists() or stat.read_text().split(") ", 1)[1].startswith(
                "Z "
            )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for pid in pids.values():
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)

"""Verify an operator-written Codex Arc profile through bounded sandbox probes."""

from __future__ import annotations

import os
import platform
import re
import sys
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Literal

from pydantic import (
    ConfigDict,
    StrictBool,
    ValidationError,
    computed_field,
    model_validator,
)

from .core.commands import CommandError, CommandRunner, run_command
from .core.git import Git
from .core.harness_names import ACCEPTED_RELEASES
from .core.pydantic import LaxSequence, ObservationModel, PublishedModel
from .core.worktree_paths import main_worktree, worktree_root
from .preflight_permissions import DroppedPermissions, dropped_permissions
from .project.settings import Settings, load_settings
from .repository.worktrees.create import resolve_worktree_root

QUALIFIED_VERSION = ACCEPTED_RELEASES["codex"]
_DEFAULT_RUNNER: CommandRunner = partial(run_command, non_interactive=True)
LIMITS = (
    "Worktree Root uses the invoking Dashpot's settings and environment; keep them consistent with the intended Lead.",
    "Predicts a fresh launch with this profile, not a resumed thread's saved permissions, "
    "a managed daemon's environment, or a Worker's environment. Run the checks inside the session too.",
    "Filesystem probes create no files. Codex may refresh its helper binaries under $CODEX_HOME/tmp/arg0-linux/. "
    "Operator-configured transport/authentication tools may execute configuration commands and update their own state within the profile's grants.",
    "Git remote and gh authentication checks do not establish push, Issue/PR write, or merge permission.",
    "No check renews a login of the gh on PATH, since stopping gh during a renewal can lose the login. "
    "What gh cannot tell without renewing it is reported as unknown, which does not pass.",
    "The permissions-profile warning reads only $CODEX_HOME/config.toml and the profile file: default_permissions "
    "and extends in both, and whether the profile file sets sandbox_mode, whose value it does not keep. It does "
    "not read a system, managed or project configuration, and it is silent where those two files do not settle "
    "the answer, and on any release or platform but the qualified one, "
    "so no warning does not prove that your rules are kept.",
)


class PreflightCheck(ObservationModel):
    """One provisioning capability and the remedy for its failure."""

    name: str
    status: Literal["passed", "failed", "skipped", "unknown"]
    detail: str
    remedy: str | None = None


class PreflightWarning(ObservationModel):
    """A consequence of the launch profile to weigh, which fails no check."""

    name: str
    detail: str
    remedy: str


class CodexPreflight(ObservationModel):
    """The bounded capabilities observed under one operator-written launch profile."""

    profile: str
    version: str | None
    worktree_root: str
    git_directory: str
    remote: str
    checks: LaxSequence[PreflightCheck]
    warnings: LaxSequence[PreflightWarning] = ()
    limits: LaxSequence[str] = LIMITS

    @computed_field
    @property
    def passed(self) -> bool:
        """Whether every applicable check passed; one that could not tell did not."""
        return bool(self.checks) and all(
            check.status in {"passed", "skipped"} for check in self.checks
        )


class _ProbeObservation(PublishedModel):
    """The closed boolean-only response from the isolated probe."""

    model_config = ConfigDict(extra="forbid")
    worktree_root: StrictBool
    git_directory: StrictBool
    uv_cache: StrictBool
    pre_commit_cache: StrictBool
    remote: StrictBool
    ssh: StrictBool | None
    git_remote: StrictBool | None
    authentication: StrictBool | None
    login_renewal_due: StrictBool

    @model_validator(mode="after")
    def consistent_remote_checks(self) -> _ProbeObservation:
        """Require a remote probe for a resolved remote, unless a login renewal held it."""
        if not self.remote and (self.git_remote, self.ssh) != (None, None):
            raise ValueError("remote probe without a remote")
        if self.remote and self.git_remote is None and not self.login_renewal_due:
            raise ValueError("missing remote probe")
        return self


_REMEDIES = {
    "worktree-root": "Grant the resolved Worktree Root in the operator-written profile, and create the directory if absent.",
    "git-directory": "Add an explicit write rule for the shared Git directory in the profile; this includes hooks and Git configuration.",
    "uv-cache": "Set UV_CACHE_DIR in the profile to an existing absolute directory covered by its write grants.",
    "pre-commit-cache": "Set PRE_COMMIT_HOME in the profile to an existing absolute directory covered by its write grants.",
    "remote": "Select an existing push remote with --remote; inspect its configuration outside the checker.",
    "ssh": "Select an operator-approved, qualified Git transport remedy for this profile and recheck its SSH configuration.",
    "git-remote": "Check the selected remote's reachability, profile network policy and transport credentials outside the checker.",
    "authentication": "Provide gh authentication through the documented external mechanism; keep credential values out of launch flags and reports.",
}


# What answers a check left unknown so that no probe could renew a login.
_LOGIN_REMEDY = (
    "Run `gh auth status` in your own terminal, outside the checker, and let it finish: "
    "it renews a login that is due and names any other cause, such as the network. Then check again."
)


def _unknown(name: str, detail: str) -> PreflightCheck:
    """Report a check that could not tell, which neither passes nor blames the login."""
    return PreflightCheck(
        name=name, status="unknown", detail=detail, remedy=_LOGIN_REMEDY
    )


def _check(name: str, passed: bool | None, detail: str) -> PreflightCheck:
    """Translate one observation into a result and an actionable remedy."""
    status = "skipped" if passed is None else "passed" if passed else "failed"
    return PreflightCheck(
        name=name,
        status=status,
        detail=detail,
        remedy=_REMEDIES[name] if passed is False else None,
    )


def _dropped_warning(dropped: DroppedPermissions) -> PreflightWarning:
    """Name the user's permissions profile that the launch drops, and how to keep it."""
    # A quoted TOML key can hold control characters, which `!r` escapes.
    if dropped.selected is None:
        return PreflightWarning(
            name="permissions-profile",
            detail=(
                "This launch selects Codex's legacy sandbox, since the profile file sets sandbox_mode and no "
                f"default_permissions, and not {dropped.own!r}, the permissions profile your Codex configuration "
                f"selects. The rules of {dropped.own!r}, any deny rules included, would not apply."
            ),
            remedy=(
                "To keep them, remove sandbox_mode from the profile file, or have the file also set "
                f"default_permissions to {dropped.own!r} or to a permissions profile that extends it."
            ),
        )
    return PreflightWarning(
        name="permissions-profile",
        detail=(
            f"This launch selects the permissions profile {dropped.selected!r}, which does not extend "
            f"{dropped.own!r}, the one your Codex configuration selects. "
            f"The rules of {dropped.own!r}, any deny rules included, would not apply."
        ),
        remedy=(
            f"To keep them, have the profile file select a permissions profile that extends {dropped.own!r}, "
            "directly or through others."
        ),
    )


def check_codex_profile(
    current: Path,
    profile: str,
    *,
    remote: str = "origin",
    worktree_root_option: Path | None = None,
    timeout: float = 10,
    runner: CommandRunner = _DEFAULT_RUNNER,
    git: Git | None = None,
    settings: Settings | None = None,
    environ: Mapping[str, str] | None = None,
) -> CodexPreflight:
    """Check one profile, changing no permission and keeping only profile names from Codex's files."""
    adapter = git if git is not None else Git(current, timeout)
    checkout = worktree_root(current, adapter)
    records = adapter.worktree_records()
    environment = os.environ if environ is None else environ
    root, _source = resolve_worktree_root(
        main_worktree(records),
        worktree_root_option,
        environment,
        load_settings() if settings is None else settings,
    )
    common = adapter.text("rev-parse", "--path-format=absolute", "--git-common-dir")
    version = None
    checks: list[PreflightCheck] = []
    dropped: DroppedPermissions | None = None
    try:
        result = runner(["codex", "--version"], checkout, timeout)
        match = (
            re.fullmatch(r"codex-cli (\d+\.\d+\.\d+)", result.stdout.strip())
            if result.returncode == 0
            else None
        )
        version = match[1] if match else None
    except (OSError, CommandError):
        pass
    qualified = version == QUALIFIED_VERSION and platform.system() == "Linux"
    checks.append(
        PreflightCheck(
            name="qualification",
            status="passed" if qualified else "failed",
            detail=f"Qualified for Codex {QUALIFIED_VERSION} on Linux."
            if qualified
            else "The installed Codex release/platform could not be qualified; no sandbox probes ran.",
            remedy=None
            if qualified
            else f"Use the retained qualified Codex {QUALIFIED_VERSION} on Linux, or qualify the selected release/platform first.",
        )
    )
    if qualified:
        # Codex runs in the checkout, so a relative CODEX_HOME starts there.
        codex_home = environment.get("CODEX_HOME") or Path.home() / ".codex"
        dropped = dropped_permissions(checkout / codex_home, profile)
        args = [
            "codex",
            "sandbox",
            "--profile",
            profile,
            "--",
            sys.executable,
            "-I",
            "-S",
            str(Path(__file__).with_name("preflight_probe.py")),
            str(root),
            common,
            remote,
            str(timeout),
        ]
        try:
            result = runner(args, checkout, timeout * 12 + 5)
            if result.returncode != 0:
                raise ValueError("probe failed")
            observed = _ProbeObservation.model_validate_json(result.stdout)
        except (OSError, CommandError, ValueError, ValidationError):
            checks.append(
                PreflightCheck(
                    name="sandbox-probes",
                    status="failed",
                    detail="The profile's sandbox probe failed, timed out, or returned an invalid result. Its raw output is withheld.",
                    remedy="Inspect the named profile and Codex sandbox diagnostics outside the checker; no grant or credential conclusion was made.",
                )
            )
        else:
            checks.extend(
                (
                    _check(
                        "worktree-root",
                        observed.worktree_root,
                        "Write-free directory grant check.",
                    ),
                    _check(
                        "git-directory",
                        observed.git_directory,
                        "Write-free shared Git-directory grant check.",
                    ),
                    _check(
                        "uv-cache",
                        observed.uv_cache,
                        "UV_CACHE_DIR must select an absolute writable directory.",
                    ),
                    _check(
                        "pre-commit-cache",
                        observed.pre_commit_cache,
                        "PRE_COMMIT_HOME must select an absolute writable directory.",
                    ),
                    _check(
                        "remote",
                        observed.remote,
                        "The selected push remote must resolve inside the profile.",
                    ),
                    _check(
                        "ssh",
                        observed.ssh,
                        "SSH configuration parsing, or not applicable to this remote.",
                    ),
                    _unknown(
                        "git-remote",
                        "ls-remote was not run: Git may ask gh for the login, and a renewal could not be ruled out.",
                    )
                    if observed.remote and observed.git_remote is None
                    else _check(
                        "git-remote",
                        observed.git_remote,
                        "ls-remote against the push destination; not run if the remote did not resolve.",
                    ),
                    _unknown(
                        "authentication",
                        "gh auth status could not tell whether the login works: it may be due for renewal, "
                        "GitHub may be out of reach, or gh may be too old or too slow to say.",
                    )
                    if observed.authentication is None
                    else _check(
                        "authentication",
                        observed.authentication,
                        "gh auth status for the active accounts, renewing no login; output discarded.",
                    ),
                )
            )
    return CodexPreflight(
        profile=profile,
        version=version,
        worktree_root=str(root),
        git_directory=common,
        remote=remote,
        checks=checks,
        warnings=() if dropped is None else (_dropped_warning(dropped),),
    )


def describe_preflight(report: CodexPreflight) -> list[str]:
    """Render the capability results, warnings, remedies and qualification limits."""
    failed = any(check.status == "failed" for check in report.checks)
    outcome = "passed" if report.passed else "failed" if failed else "not confirmed"
    lines = [
        f"Codex profile {report.profile}: {outcome}",
        f"Worktree Root: {report.worktree_root}",
        f"Git directory: {report.git_directory}",
    ]
    for check in report.checks:
        lines.append(f"{check.status}: {check.name}: {check.detail}")
        if check.remedy:
            lines.append(f"  Remedy: {check.remedy}")
    for warning in report.warnings:
        lines.append(f"warning: {warning.name}: {warning.detail}")
        lines.append(f"  Remedy: {warning.remedy}")
    return [*lines, *report.limits]

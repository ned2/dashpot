"""Where the deletion of a Branch at a remote goes, against real Git on disk."""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.core.commands import CommandResult, run_command
from dashpot.core.event_log import EventLogDestination
from dashpot.core.git import Git
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.repository.cleanup import (
    BranchCleanupRequest,
    CleanupPreview,
    CleanupReport,
    CleanupTarget,
    WorktreeCleanupRequest,
    describe_cleanup_preview,
    describe_cleanup_report,
    inspect_cleanup,
    perform_cleanup,
)
from dashpot.serialization import cleanup_report_document
from factories import git
from helpers import written_text
from test_cleanup import (
    branch,
    commit,
    confirm,
    install_hook,
    integrate,
    linked,
    repo,
    serve,
    served_feature,
)

FEAT = "remote:origin:refs/heads/feat"
# Made up. ``file://`` ignores it, so a push with it still works offline.
SECRET = "s3cr3t-t0ken"


def copy_of(bare: Path, name: str = "other.git") -> Path:
    other = bare.parent / name
    git(bare.parent, "clone", "-q", "--bare", str(bare), str(other))
    return other


def split_feature(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    """A served ``feat`` whose ``origin`` is fetched from one copy and pushed to another."""
    root, bare, tip = served_feature(tmp_path)
    other = copy_of(bare)
    git(root, "remote", "set-url", "--push", "origin", str(other))
    return root, bare, other, tip


def preview_of(root: Path) -> tuple[BranchCleanupRequest, CleanupPreview]:
    request = BranchCleanupRequest(root, "feat")
    return request, inspect_cleanup(request)


def at_remote(preview: CleanupPreview) -> CleanupTarget:
    target = preview.target(FEAT)
    assert target is not None
    return target


def delete(root: Path) -> CleanupReport:
    request, preview = preview_of(root)
    return perform_cleanup(confirm(request, preview, FEAT))


def refs(bare: Path) -> list[str]:
    return git(bare, "for-each-ref").splitlines()


def test_the_preview_and_report_name_a_push_destination_elsewhere(
    tmp_path: Path,
) -> None:
    root, bare, other, tip = split_feature(tmp_path)
    request, preview = preview_of(root)

    target = at_remote(preview)
    assert target.available is True
    assert (target.push_destination, target.fetched_from) == (str(other), str(bare))
    assert target.pushed_elsewhere is True
    note = (
        f"push destination: {other}, but refs/remotes/origin/feat is fetched from "
        f"{bare}; check that both are the same repository"
    )
    assert f"      → {note}" in describe_cleanup_preview(preview)
    planned = perform_cleanup(confirm(request, preview, FEAT), dry_run=True)
    assert f"     {note}" in describe_cleanup_report(planned)

    report = perform_cleanup(confirm(request, preview, FEAT))

    (result,) = report.results
    assert result.outcome == "deleted"
    assert result.detail == (
        f"deleted feat at origin, which was at {tip[:7]}; Git dropped "
        f"refs/remotes/origin/feat, which the next Remote Fetch brings back if "
        f"{bare} still has the Branch"
    )
    assert f"      {note}" in describe_cleanup_report(report)
    assert git(other, "for-each-ref", "refs/heads/feat") == ""
    assert git(bare, "rev-parse", "feat") == tip


def test_a_worktree_preview_names_the_destination_too(tmp_path: Path) -> None:
    root, _bare, other, _tip = split_feature(tmp_path)
    preview = inspect_cleanup(
        WorktreeCleanupRequest(root, linked(tmp_path, root, "feat"))
    )
    assert at_remote(preview).push_destination == str(other)


def test_a_push_rewrite_to_another_repository_is_named(tmp_path: Path) -> None:
    root, bare, _tip = served_feature(tmp_path)
    other = copy_of(bare)
    git(root, "config", f"url.{other}.pushInsteadOf", str(bare))

    target = at_remote(preview_of(root)[1])

    assert (target.push_destination, target.fetched_from) == (str(other), str(bare))


@pytest.mark.parametrize("change", ["pushurl", "url", "insteadOf", "pushInsteadOf"])
def test_a_changed_push_destination_refuses_the_confirmation(
    tmp_path: Path, change: str
) -> None:
    root, bare, tip = served_feature(tmp_path)
    other = copy_of(bare)
    request, preview = preview_of(root)
    if change in {"pushurl", "url"}:
        git(root, "config", f"remote.origin.{change}", str(other))
    else:
        git(root, "config", f"url.{other}.{change}", str(bare))

    report = perform_cleanup(confirm(request, preview, FEAT))

    assert (report.changed, report.performed, report.results) == (True, False, ())
    assert at_remote(report.preview).push_destination == str(other)
    for holder in (bare, other):
        assert git(holder, "rev-parse", "feat") == tip
    # The revised preview can be confirmed in its turn.
    again = perform_cleanup(confirm(request, report.preview, FEAT))
    assert again.succeeded is True
    assert git(other, "for-each-ref", "refs/heads/feat") == ""
    assert git(bare, "rev-parse", "feat") == tip


def test_a_changed_fetch_source_refuses_the_confirmation(tmp_path: Path) -> None:
    root, bare, other, _tip = split_feature(tmp_path)
    request, preview = preview_of(root)
    git(root, "remote", "set-url", "origin", str(copy_of(bare, "third.git")))

    report = perform_cleanup(confirm(request, preview, FEAT))

    assert report.changed is True
    assert git(other, "for-each-ref", "refs/heads/feat") != ""


@pytest.mark.parametrize("at_source", ["kept", "gone"])
def test_a_branch_absent_at_the_destination_is_told_of_the_destination(
    tmp_path: Path, at_source: str
) -> None:
    root, bare, other, _tip = split_feature(tmp_path)
    git(other, "update-ref", "-d", "refs/heads/feat")
    if at_source == "gone":
        git(bare, "update-ref", "-d", "refs/heads/feat")

    (result,) = delete(root).results

    assert result.outcome == "already-absent"
    assert result.detail == (
        f"{other} does not have feat; refs/remotes/origin/feat is fetched from "
        f"{bare}, and the next Remote Fetch prunes it only if the Branch is gone there"
    )


@pytest.mark.parametrize("at_source", ["kept", "gone"])
def test_a_branch_moved_at_the_destination_is_refused(
    tmp_path: Path, at_source: str
) -> None:
    root, bare, other, tip = split_feature(tmp_path)
    git(other, "update-ref", "refs/heads/feat", "main~1")
    if at_source == "gone":
        git(bare, "update-ref", "-d", "refs/heads/feat")

    (result,) = delete(root).results

    check = (
        'git ls-remote --heads "$(git remote get-url --push origin)" refs/heads/feat'
    )
    assert result.outcome == "refused"
    assert result.detail == (
        f"{other} does not have feat at the leased {tip[:7]}, the commit last "
        f"fetched from {bare}; see what it has with: {check}; if both are the same "
        f"repository, fetch in the dashboard (or git fetch --prune origin), then "
        f"confirm against the revised preview"
    )
    answer = subprocess.run(
        ["sh", "-c", check], cwd=root, capture_output=True, text=True, check=True
    )
    assert answer.stdout.split() == [
        git(other, "rev-parse", "feat"),
        "refs/heads/feat",
    ]


def test_asking_after_a_refused_lease_runs_no_hook_and_writes_nothing(
    tmp_path: Path,
) -> None:
    root, _bare, other, tip = split_feature(tmp_path)
    git(other, "update-ref", "refs/heads/feat", "main~1")
    runs = tmp_path / "runs"
    install_hook(root, "pre-push", f"echo run >> '{runs}'\n")
    before = refs(other)

    delete(root)

    # Once for the push itself.
    assert runs.read_text() == "run\n"
    assert refs(other) == before
    assert git(root, "rev-parse", "refs/remotes/origin/feat") == tip


@pytest.mark.parametrize(
    "setting",
    [None, ("push.recurseSubmodules", "only"), ("push.followTags", "true")],
    ids=["neither", "submodules-only", "follow-tags"],
)
def test_the_printed_recovery_restores_the_branch_and_nothing_else(
    tmp_path: Path, setting: tuple[str, str] | None
) -> None:
    root, bare, _tip = served_feature(tmp_path)
    if setting is not None:
        git(root, "config", *setting)
    git(root, "tag", "-a", "v1", "-m", "v1", "main")
    before = refs(bare)
    _request, preview = preview_of(root)
    previewed = at_remote(preview).consequences[0].partition("recreate with: ")[2]

    report = delete(root)

    (result,) = report.results
    assert refs(bare) != before
    assert result.recovery == previewed
    assert f"      recover: {previewed}" in describe_cleanup_report(report)
    subprocess.run(shlex.split(previewed), cwd=root, check=True, capture_output=True)
    assert refs(bare) == before


def credentialed(path: Path, userinfo: str) -> str:
    return f"file://{userinfo}@localhost{path}"


@pytest.mark.parametrize(
    ("configured", "userinfo"),
    [
        ("url", f"alice:{SECRET}"),
        ("pushurl", SECRET),
        ("pushInsteadOf", f"{SECRET}:x-oauth-basic"),
        ("pushurl", f"alice:x {SECRET}"),
    ],
)
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
@pytest.mark.parametrize("outcome", ["deleted", "already-absent", "refused", "hook"])
def test_no_credential_reaches_an_output_or_the_event_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    configured: str,
    userinfo: str,
    as_json: bool,
    outcome: str,
) -> None:
    root, bare, _tip = served_feature(tmp_path)
    url = credentialed(bare, userinfo)
    if configured == "pushInsteadOf":
        git(root, "config", f"url.{url}.pushInsteadOf", str(bare))
    else:
        git(root, "config", f"remote.origin.{configured}", url)
    if outcome == "already-absent":
        git(bare, "update-ref", "-d", "refs/heads/feat")
    elif outcome == "refused":
        git(bare, "update-ref", "refs/heads/feat", "main~1")
    elif outcome == "hook":
        # Git gives the hook the whole URL.
        install_hook(root, "pre-push", 'echo "fatal: no push to $2" >&2\nexit 1\n')
    monkeypatch.chdir(root)
    monkeypatch.setenv(LEVEL_VARIABLE, "full")
    log = EventLogDestination(tmp_path / "events")
    command = ["branch", "delete", "feat", "--remote", "origin"]
    command += ["--json"] if as_json else []

    cli.main([*command, "--dry-run"], event_log=log)
    shown = f"file://localhost{bare}"
    told = capsys.readouterr()
    assert shown in told.out
    cli.main(command, event_log=log)
    performed = capsys.readouterr()

    assert shown in performed.out
    if outcome == "hook":
        # In free text, where a credential holding a space starts is a guess.
        guessed = shown.replace("localhost", "***@localhost")
        words = f"fatal: no push to {guessed if ' ' in userinfo else shown}"
        assert words in performed.out
    else:
        assert outcome in performed.out
    events = written_text(log.directory)
    assert '"push"' in events
    for text in (told.out, told.err, performed.out, performed.err, events):
        assert SECRET not in text


def test_a_changed_credential_alone_is_not_another_destination(tmp_path: Path) -> None:
    root, bare, _tip = served_feature(tmp_path)
    git(root, "remote", "set-url", "--push", "origin", credentialed(bare, "a:old"))
    request, preview = preview_of(root)
    git(root, "remote", "set-url", "--push", "origin", credentialed(bare, "b:new"))

    report = perform_cleanup(confirm(request, preview, FEAT))

    assert report.succeeded is True
    document = json.dumps(cleanup_report_document(report))
    assert "a:old" not in document and "b:new" not in document


def test_a_credential_on_one_url_alone_is_not_elsewhere(tmp_path: Path) -> None:
    root = repo(tmp_path)
    branch(root, "feat")
    integrate(root, "feat")
    serve(tmp_path, root, "feat")
    git(root, "remote", "set-url", "origin", "https://host/r.git")
    git(root, "remote", "set-url", "--push", "origin", f"https://a:{SECRET}@host/r.git")

    target = at_remote(preview_of(root)[1])

    assert target.push_destination == target.fetched_from == "https://host/r.git"
    assert target.pushed_elsewhere is False


def test_a_configuration_git_cannot_read_is_reported_without_its_credential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _bare, _tip = served_feature(tmp_path)
    with (root / ".git" / "config").open("a") as config:
        config.write(f'[url "https://a:{SECRET}@host/"]\n\tinsteadOf\n')
    monkeypatch.chdir(root)

    assert cli.main(["branch", "delete", "feat", "--remote", "origin"]) != 0

    told = capsys.readouterr()
    assert told.out + told.err != ""
    assert SECRET not in told.out + told.err


def test_a_status_git_refuses_blocks_without_the_credential(tmp_path: Path) -> None:
    root = repo(tmp_path)
    branch(root, "feat")
    integrate(root, "feat")
    worktree = linked(tmp_path, root, "feat")

    def refusing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if args[1] == "status":
            return CommandResult(
                list(args), 128, "", f"fatal: bad 'https://a:{SECRET}@host/'\n"
            )
        return run_command(args, cwd, timeout)

    preview = inspect_cleanup(
        WorktreeCleanupRequest(root, worktree), git=Git(root, 5, refusing)
    )

    details = [one.detail for target in preview.targets for one in target.blockers]
    assert sum("bad 'https://host/'" in detail for detail in details) == 2
    assert SECRET not in json.dumps(preview.model_dump(mode="json"))


def test_a_moved_tip_at_one_repository_reads_as_before(tmp_path: Path) -> None:
    root, bare, tip = served_feature(tmp_path)
    writer = tmp_path / "writer"
    git(tmp_path, "clone", "-q", "-b", "feat", str(bare), str(writer))
    commit(writer, "elsewhere")
    git(writer, "push", "-q", "origin", "feat")

    (result,) = delete(root).results

    assert result.outcome == "refused"
    assert result.detail.startswith(
        f"origin no longer has feat at the leased {tip[:7]}"
    )

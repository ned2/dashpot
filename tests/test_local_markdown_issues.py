from __future__ import annotations

import errno
import json
import os
import tempfile
import unittest
from collections.abc import Generator, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from dashpot.core.issue_profile import IssueProfile, conform_issue
from dashpot.issues.issue_sources import IssueSourceRefreshError, parse_issue_hint
from dashpot.issues.local_markdown_issues import LocalMarkdownIssuesSource
from factories import local_issue_document
from helpers import semantically_equivalent
from issue_source_conformance import (
    assert_duplicate_identity_is_refused,
    assert_duplicate_number_is_refused,
    assert_fresh_observation,
    assert_stale_observation,
    assert_unavailable_observation,
)

ROOT = Path(__file__).parents[1]
RAW_FIXTURE = ROOT / "tests" / "fixtures" / "local-markdown" / "ISSUES.md"
EXPECTED_FIXTURE = ROOT / "conformance" / "issue" / "fixtures" / "markdown.json"
PROJECT_ID = "project:01947e42-3f67-7c38-a41c-218df18a169b"


def location_path(issue: IssueProfile) -> str:
    """The Repository-relative path of a Local Issue's location."""
    assert issue.location.kind == "markdown"
    return issue.location.path


def local_document(
    *, issue_id: str, reference: str, title: str, number: int = 9
) -> str:
    return local_issue_document(
        issue_id=issue_id, reference=reference, title=title, number=number
    )


def linked_checkout(parent: Path) -> tuple[Path, Path]:
    """An empty checkout's path through a link, and its resolved path.

    macOS links ``/var``, where its temporary directories are. The link here
    makes the two paths differ on every platform.
    """
    resolved = parent.resolve() / "repository"
    resolved.mkdir()
    link = parent / "link"
    link.symlink_to(resolved, target_is_directory=True)
    return link, resolved


class LocalMarkdownIssuesSourceTests(unittest.TestCase):
    def test_refresh_matches_the_conformance_fixture(self) -> None:
        source = LocalMarkdownIssuesSource(
            RAW_FIXTURE.parent,
            issues_path=Path("ISSUES.md"),
            project_id=PROJECT_ID,
            clock=lambda: "2026-08-26T10:00:00Z",
        )

        observation = source.refresh()

        expected = conform_issue(json.loads(EXPECTED_FIXTURE.read_text()))
        assert_fresh_observation(
            self,
            observation,
            attempted_at="2026-08-26T10:00:00Z",
            expected_issues=[expected],
        )
        self.assertEqual({}, observation.label_colors)
        self.assertEqual({}, observation.issue_activity)

    def test_directory_refresh_orders_by_posix_path_not_by_path_parts(self) -> None:
        # "a-b.md" precedes "a/b.md" as text, and it is the text the contract
        # orders by; comparing Paths part by part would reverse them.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            (issues / "a").mkdir(parents=True)
            (issues / "a" / "b.md").write_text(
                local_document(
                    issue_id="I_nested", number=2, reference="nested", title="Nested"
                )
            )
            (issues / "a-b.md").write_text(
                local_document(
                    issue_id="I_flat", number=1, reference="flat", title="Flat"
                )
            )

            observation = LocalMarkdownIssuesSource(
                root, issues_path=Path("issues"), project_id=PROJECT_ID
            ).refresh()

        self.assertEqual(
            ["issues/a-b.md", "issues/a/b.md"],
            [location_path(issue) for issue in observation.issues],
        )

    def test_directory_refresh_collects_markdown_files_in_path_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            (issues / "z-last.md").write_text(
                local_document(
                    issue_id="I_last",
                    number=2,
                    reference="last",
                    title="Last by path",
                )
            )
            (issues / "a-first.md").write_text(
                local_document(
                    issue_id="I_first",
                    number=1,
                    reference="first",
                    title="First by path",
                )
            )

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("fresh", observation.status)
        self.assertEqual(
            ["I_first", "I_last"], [issue.id for issue in observation.issues]
        )
        self.assertEqual(
            ["issues/a-first.md", "issues/z-last.md"],
            [location_path(issue) for issue in observation.issues],
        )

    def test_version_genealogy_is_not_part_of_local_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = local_document(
                issue_id="I_versioned",
                reference="versioned",
                title="Versioned",
            ).replace("{", '{\n  "schemaVersion": 1,', 1)
            (root / "versioned.md").write_text(document)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("versioned.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual("markdown-profile", observation.diagnostics[0].code)
        self.assertIn("schemaVersion", observation.diagnostics[0].message)

    def test_issue_number_is_required_local_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = local_document(
                issue_id="I_missing_number",
                reference="missing-number",
                title="Missing number",
            ).replace('  "number": 9,\n', "")
            (root / "missing-number.md").write_text(document)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("missing-number.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual("markdown-profile", observation.diagnostics[0].code)
        self.assertIn("missing fields: number", observation.diagnostics[0].message)

    def test_configured_path_cannot_escape_the_repository_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            parent = Path(temporary_directory)
            root, resolved_root = linked_checkout(parent)
            outside = parent / "outside.md"
            outside.write_text(
                local_document(
                    issue_id="I_outside",
                    reference="outside",
                    title="Outside the repository",
                )
            )

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("../outside.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual((), observation.issues)
        self.assertEqual("markdown-path", observation.diagnostics[0].code)
        self.assertEqual(
            "Configured Local Issue path must stay inside the checkout "
            f"{resolved_root}: ../outside.md",
            observation.diagnostics[0].message,
        )

    def test_discovered_file_symlink_cannot_escape_the_repository_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            parent = Path(temporary_directory)
            root, resolved_root = linked_checkout(parent)
            issues = root / "issues"
            issues.mkdir()
            outside = parent / "outside.md"
            outside.write_text(
                local_document(
                    issue_id="I_outside",
                    reference="outside",
                    title="Outside the repository",
                )
            )
            (issues / "linked.md").symlink_to(outside)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual("markdown-path", observation.diagnostics[0].code)
        self.assertEqual(
            f"{resolved_root / 'issues' / 'linked.md'}: Local Issue files must stay "
            f"inside the checkout {resolved_root}",
            observation.diagnostics[0].message,
        )

    def test_missing_source_is_not_an_empty_issue_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            observation = LocalMarkdownIssuesSource(
                Path(temporary_directory),
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual((), observation.issues)
        self.assertEqual("markdown-not-found", observation.diagnostics[0].code)

    def test_permission_failure_is_distinct_from_malformed_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issue_path = root / "issue.md"
            issue_path.touch()
            source = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issue.md"),
                project_id=PROJECT_ID,
                clock=lambda: "2026-08-26T10:00:00Z",
            )

            with patch.object(
                Path, "read_bytes", side_effect=PermissionError("permission denied")
            ):
                observation = source.refresh()

        assert_unavailable_observation(
            self,
            observation,
            attempted_at="2026-08-26T10:00:00Z",
            source_name="local-markdown-issues",
            diagnostic_code="markdown-permission",
        )

    def test_existing_empty_directory_is_a_fresh_empty_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "issues").mkdir()

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("fresh", observation.status)
        self.assertEqual((), observation.issues)
        self.assertEqual((), observation.diagnostics)

    def test_duplicate_issue_identity_fails_the_whole_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            for filename, reference in (("first.md", "first"), ("second.md", "second")):
                (issues / filename).write_text(
                    local_document(
                        issue_id="I_duplicate",
                        reference=reference,
                        title=reference.title(),
                    )
                )

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
                clock=lambda: "2026-08-26T10:00:00Z",
            ).refresh()

        assert_duplicate_identity_is_refused(
            self,
            observation,
            attempted_at="2026-08-26T10:00:00Z",
            source_name="local-markdown-issues",
            diagnostic_code="markdown-duplicate-identity",
            issue_id="I_duplicate",
            seen_at=("issues/first.md", "issues/second.md"),
        )

    def test_duplicate_issue_number_fails_the_whole_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            for filename, issue_id in (
                ("first.md", "I_first"),
                ("second.md", "I_second"),
            ):
                (issues / filename).write_text(
                    local_document(
                        issue_id=issue_id,
                        number=17,
                        reference=filename.removesuffix(".md"),
                        title=issue_id,
                    )
                )

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
                clock=lambda: "2026-08-26T10:00:00Z",
            ).refresh()

        assert_duplicate_number_is_refused(
            self,
            observation,
            attempted_at="2026-08-26T10:00:00Z",
            source_name="local-markdown-issues",
            diagnostic_code="markdown-duplicate-number",
            issue_number=17,
            seen_at=("issues/first.md", "issues/second.md"),
        )

    def test_failure_retains_last_good_issues_isolated_from_the_caller(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issue_path = root / "issue.md"
            issue_path.write_text(
                local_document(
                    issue_id="I_last_good",
                    reference="last-good",
                    title="Last good",
                )
            )
            times = iter(["2026-08-26T10:00:00Z", "2026-08-26T10:01:00Z"])
            source = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issue.md"),
                project_id=PROJECT_ID,
                clock=lambda: next(times),
            )
            fresh = source.refresh()
            expected = list(fresh.issues)
            # The whole observation is frozen: a caller cannot swap an
            # element, so the retained collection needs no defensive copy.
            # The ty ignore silences the static rejection of exactly the
            # runtime mutation this test proves is refused.
            with self.assertRaises(TypeError):
                fresh.issues[0] = conform_issue(  # ty: ignore[invalid-assignment]
                    dict(
                        expected[0].model_dump(mode="json", by_alias=True),
                        title="caller mutation",
                    )
                )
            issue_path.write_text("not a Local Issue")

            stale = source.refresh()

        assert_stale_observation(
            self,
            stale,
            attempted_at="2026-08-26T10:01:00Z",
            last_good_at="2026-08-26T10:00:00Z",
            source_name="local-markdown-issues",
            diagnostic_code="markdown-malformed",
            expected_issues=expected,
        )

    def test_document_cannot_override_source_owned_project_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = local_document(
                issue_id="I_override",
                reference="override",
                title="Override",
            ).replace(
                '"id": "I_override",',
                '"id": "I_override",\n  "projectId": "project:other",',
            )
            (root / "override.md").write_text(document)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("override.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual("markdown-profile", observation.diagnostics[0].code)
        self.assertIn("projectId", observation.diagnostics[0].message)

    def test_duplicate_json_metadata_keys_are_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = local_document(
                issue_id="I_first_value",
                reference="duplicate-key",
                title="Duplicate key",
            ).replace(
                '"id": "I_first_value",',
                '"id": "I_first_value",\n  "id": "I_second_value",',
            )
            (root / "duplicate-key.md").write_text(document)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("duplicate-key.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual("markdown-malformed", observation.diagnostics[0].code)
        self.assertIn("duplicate metadata key", observation.diagnostics[0].message)

    def test_one_malformed_file_names_the_file_and_fails_the_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            (issues / "good.md").write_text(
                local_document(
                    issue_id="I_good",
                    reference="good",
                    title="Good",
                )
            )
            (issues / "bad.md").write_text("not a Local Issue")

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("unavailable", observation.status)
        self.assertEqual((), observation.issues)
        self.assertEqual("markdown-malformed", observation.diagnostics[0].code)
        self.assertIn("issues/bad.md", observation.diagnostics[0].message)

    def test_a_file_that_is_not_utf_8_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            document = local_document(issue_id="I_bad", reference="bad", title="Café")
            (issues / "bad.md").write_bytes(document.encode("latin-1"))
            source = LocalMarkdownIssuesSource(
                root, issues_path=Path("issues"), project_id=PROJECT_ID
            )

            observation = source.refresh()
            # Its own slug reads the one file first, then refuses alike.
            with self.assertRaises(IssueSourceRefreshError) as caught:
                source.find(parse_issue_hint("bad"))

        self.assertEqual("markdown-malformed", observation.diagnostics[0].code)
        self.assertEqual("markdown-malformed", caught.exception.code)
        for message in (observation.diagnostics[0].message, str(caught.exception)):
            self.assertIn("issues/bad.md: Local Issue is not valid UTF-8", message)

    def test_body_preserves_nested_markdown(self) -> None:
        body = "\n".join(
            [
                "Introduction.",
                "",
                "## Details",
                "",
                "```text",
                "---",
                "```",
            ]
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            document = local_document(
                issue_id="I_markdown_body",
                reference="markdown-body",
                title="Markdown body",
            ).replace("A complete local Issue.", body)
            (root / "body.md").write_text(document)

            observation = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("body.md"),
                project_id=PROJECT_ID,
            ).refresh()

        self.assertEqual("fresh", observation.status)
        self.assertEqual(body, observation.issues[0].body)

    def test_moving_a_document_changes_only_its_location(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir()
            original_path = issues / "original.md"
            original_path.write_text(
                local_document(
                    issue_id="I_moved",
                    reference="moved",
                    title="Moved",
                )
            )
            source = LocalMarkdownIssuesSource(
                root,
                issues_path=Path("issues"),
                project_id=PROJECT_ID,
            )
            before = source.refresh().issues[0]
            moved_path = issues / "nested" / "moved.md"
            moved_path.parent.mkdir()
            original_path.rename(moved_path)

            after = source.refresh().issues[0]

        self.assertTrue(semantically_equivalent(before, after))
        self.assertEqual(before.updated_at, after.updated_at)
        self.assertEqual("issues/original.md", location_path(before))
        self.assertEqual("issues/nested/moved.md", location_path(after))


class LocalMarkdownIssuesFindTests(unittest.TestCase):
    def broken_sibling_source(self, root: Path) -> LocalMarkdownIssuesSource:
        """A directory whose one broken document fails every full refresh."""
        issues = root / "issues"
        issues.mkdir(parents=True)
        (issues / "flat.md").write_text(
            local_document(issue_id="I_flat", number=1, reference="flat", title="Flat")
        )
        (issues / "broken.md").write_text("not a Local Issue document\n")
        return LocalMarkdownIssuesSource(
            root, issues_path=Path("issues"), project_id=PROJECT_ID
        )

    def test_find_reads_only_the_slugs_conventional_document(self) -> None:
        # The broken sibling proves cheapness: a full refresh fails on it,
        # so a resolved slug hint can only have read its one document.
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = self.broken_sibling_source(Path(temporary_directory))

            self.assertNotEqual("fresh", source.refresh().status)
            issue = source.find(parse_issue_hint("flat"))

        assert issue is not None
        self.assertEqual("flat", issue.reference)
        self.assertEqual("issues/flat.md", location_path(issue))

    def test_find_by_number_still_scans_the_whole_collection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = self.broken_sibling_source(Path(temporary_directory))

            with self.assertRaises(IssueSourceRefreshError):
                source.find(parse_issue_hint("1"))

    def test_find_refuses_a_malformed_conventional_document(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = self.broken_sibling_source(Path(temporary_directory))

            with self.assertRaises(IssueSourceRefreshError) as caught:
                source.find(parse_issue_hint("broken"))

        self.assertEqual("markdown-malformed", caught.exception.code)
        self.assertIn("issues/broken.md", str(caught.exception))

    def test_find_falls_back_to_the_scan_when_the_slug_names_no_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            issues = root / "issues"
            issues.mkdir(parents=True)
            # The document lives away from its conventional path, so only
            # the full scan can resolve it.
            (issues / "renamed.md").write_text(
                local_document(
                    issue_id="I_moved", number=2, reference="moved", title="Moved"
                )
            )
            source = LocalMarkdownIssuesSource(
                root, issues_path=Path("issues"), project_id=PROJECT_ID
            )

            issue = source.find(parse_issue_hint("moved"))

        assert issue is not None
        self.assertEqual("issues/renamed.md", location_path(issue))


def issues_source(root: Path, path: str = "issues") -> LocalMarkdownIssuesSource:
    return LocalMarkdownIssuesSource(
        root, issues_path=Path(path), project_id=PROJECT_ID
    )


def nested_collection(root: Path) -> Path:
    """A waiting Issue, and in ``issues/child`` the one Issue that blocks it."""
    issues = root / "issues"
    (issues / "child").mkdir(parents=True)
    (issues / "waiting.md").write_text(
        local_document(
            issue_id="I_waiting", number=1, reference="waiting", title="Waiting"
        )
    )
    (issues / "child" / "blocks.md").write_text(
        local_document(
            issue_id="I_blocker", number=2, reference="blocker", title="Blocker"
        )
    )
    return issues


@contextmanager
def unreadable(directory: Path) -> Generator[None]:
    """Take every permission on a directory away, and give it back afterwards."""
    mode = directory.stat().st_mode
    directory.chmod(0)
    try:
        yield
    finally:
        directory.chmod(mode)


needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root lists any directory"
)
# The configured directory itself, and one below it with a readable sibling.
either_directory = pytest.mark.parametrize("unlisted", ["issues", "issues/child"])


@needs_permissions
@either_directory
def test_a_directory_that_cannot_be_listed_keeps_the_last_issues_stale(
    tmp_path: Path, unlisted: str
) -> None:
    nested_collection(tmp_path)
    source = issues_source(tmp_path)
    good = source.refresh()
    assert [issue.id for issue in good.issues] == ["I_blocker", "I_waiting"]

    with unreadable(tmp_path / unlisted):
        stale = source.refresh()
    recovered = source.refresh()

    assert stale.status == "stale"
    assert stale.issues == good.issues
    assert stale.last_good_at == good.last_good_at
    (diagnostic,) = stale.diagnostics
    assert diagnostic.code == "markdown-permission"
    assert f"'{tmp_path.resolve() / unlisted}'" in diagnostic.message
    assert recovered.status == "fresh"
    assert recovered.issues == good.issues
    assert recovered.diagnostics == ()


@needs_permissions
@either_directory
def test_a_directory_that_cannot_be_listed_leaves_a_first_collection_unavailable(
    tmp_path: Path, unlisted: str
) -> None:
    nested_collection(tmp_path)

    with unreadable(tmp_path / unlisted):
        observation = issues_source(tmp_path).refresh()

    assert observation.status == "unavailable"
    assert observation.issues == ()
    (diagnostic,) = observation.diagnostics
    assert diagnostic.code == "markdown-permission"
    assert f"'{tmp_path.resolve() / unlisted}'" in diagnostic.message


@either_directory
def test_any_other_error_listing_a_directory_fails_the_collection(
    tmp_path: Path, unlisted: str
) -> None:
    nested_collection(tmp_path)
    failing = str(tmp_path.resolve() / unlisted)
    scandir = os.scandir

    def out_of_descriptors(
        path: str,
    ) -> AbstractContextManager[Iterator[os.DirEntry[str]]]:
        if os.fspath(path) == failing:
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE), path)
        return scandir(path)

    with patch.object(os, "scandir", out_of_descriptors):
        observation = issues_source(tmp_path).refresh()

    assert observation.status == "unavailable"
    (diagnostic,) = observation.diagnostics
    assert diagnostic.code == "markdown-io"
    assert f"'{failing}'" in diagnostic.message


def test_hidden_and_linked_files_are_collected_but_linked_directories_are_not(
    tmp_path: Path,
) -> None:
    issues = nested_collection(tmp_path)
    (issues / ".hidden").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for number, path in enumerate(
        (
            issues / ".hidden.md",
            issues / ".hidden" / "inside.md",
            elsewhere / "target.md",
        ),
        start=3,
    ):
        path.write_text(
            local_document(
                issue_id=f"I_{number}",
                number=number,
                reference=f"issue-{number}",
                title="Found",
            )
        )
    (issues / "linked.md").symlink_to(elsewhere / "target.md")
    (issues / "linked-directory").symlink_to(elsewhere, target_is_directory=True)
    (issues / "notes.txt").write_text("not an Issue")
    (issues / "UPPER.MD").write_text("not an Issue")

    observation = issues_source(tmp_path).refresh()

    assert observation.status == "fresh", observation.diagnostics
    assert [location_path(issue) for issue in observation.issues] == [
        "issues/.hidden.md",
        "issues/.hidden/inside.md",
        "issues/child/blocks.md",
        "issues/linked.md",
        "issues/waiting.md",
    ]


def test_a_link_to_a_directory_named_as_an_issue_file_fails_the_collection(
    tmp_path: Path,
) -> None:
    issues = nested_collection(tmp_path)
    (issues / "linked.md").symlink_to(issues / "child", target_is_directory=True)

    observation = issues_source(tmp_path).refresh()

    assert observation.status == "unavailable"
    assert observation.diagnostics[0].code == "markdown-io"


def test_a_directory_named_as_an_issue_file_is_listed_as_a_directory(
    tmp_path: Path,
) -> None:
    issues = nested_collection(tmp_path)
    (issues / "child").rename(issues / "child.md")

    observation = issues_source(tmp_path).refresh()

    assert observation.status == "fresh", observation.diagnostics
    assert [location_path(issue) for issue in observation.issues] == [
        "issues/child.md/blocks.md",
        "issues/waiting.md",
    ]


@needs_permissions
@either_directory
def test_find_refuses_rather_than_missing_while_a_directory_cannot_be_listed(
    tmp_path: Path, unlisted: str
) -> None:
    nested_collection(tmp_path)
    source = issues_source(tmp_path)

    with unreadable(tmp_path / unlisted):
        for hint in ("blocker", "2"):
            with pytest.raises(IssueSourceRefreshError) as caught:
                source.find(parse_issue_hint(hint))
            assert caught.value.code == "markdown-permission"
            assert str(tmp_path.resolve() / unlisted) in str(caught.value)


def configure_below(tmp_path: Path, configured: str) -> Path:
    """A collection at ``outer/issues``, and ``link`` to it. The parent is returned."""
    outer = tmp_path / "outer"
    outer.mkdir()
    nested_collection(tmp_path).rename(outer / "issues")
    (tmp_path / "link").symlink_to(outer / "issues", target_is_directory=True)
    (tmp_path / "link.md").symlink_to(outer / "issues" / "waiting.md")
    assert (tmp_path / configured).exists()
    return outer


# Below a directory, and links whose targets are below it.
below_a_directory = pytest.mark.parametrize(
    "configured", ["outer/issues", "outer/issues/waiting.md", "link", "link.md"]
)


@needs_permissions
@below_a_directory
def test_a_path_that_cannot_be_reached_is_a_permission_and_not_an_absence(
    tmp_path: Path, configured: str
) -> None:
    outer = configure_below(tmp_path, configured)
    source = issues_source(tmp_path, configured)
    with unreadable(outer):
        unavailable = source.refresh()
    good = source.refresh()
    with unreadable(outer):
        stale = source.refresh()

    assert unavailable.status == "unavailable"
    assert unavailable.issues == ()
    assert good.status == "fresh", good.diagnostics
    assert stale.status == "stale"
    assert stale.issues == good.issues
    for observation in (unavailable, stale):
        (diagnostic,) = observation.diagnostics
        assert diagnostic.code == "markdown-permission"
        assert f"'{tmp_path.resolve() / configured}'" in diagnostic.message


@needs_permissions
@below_a_directory
def test_find_refuses_while_the_configured_path_cannot_be_reached(
    tmp_path: Path, configured: str
) -> None:
    outer = configure_below(tmp_path, configured)
    source = issues_source(tmp_path, configured)

    with unreadable(outer):
        for hint in ("waiting", "1"):
            with pytest.raises(IssueSourceRefreshError) as caught:
                source.find(parse_issue_hint(hint))
            assert caught.value.code == "markdown-permission"
            assert str(tmp_path.resolve() / configured) in str(caught.value)


@pytest.mark.parametrize(
    "configured", ["absent", "absent/issues", "issues/waiting.md/below", "dangling"]
)
def test_a_path_that_is_absent_is_still_not_found(
    tmp_path: Path, configured: str
) -> None:
    nested_collection(tmp_path)
    (tmp_path / "dangling").symlink_to(tmp_path / "gone")

    observation = issues_source(tmp_path, configured).refresh()

    assert observation.status == "unavailable"
    (diagnostic,) = observation.diagnostics
    assert diagnostic.code == "markdown-not-found"
    assert diagnostic.message == (
        f"Configured Local Issue path does not exist: {tmp_path.resolve() / configured}"
    )


def test_a_path_that_links_to_itself_is_reported_as_that(tmp_path: Path) -> None:
    (tmp_path / "loop").symlink_to(tmp_path / "loop")

    observation = issues_source(tmp_path, "loop").refresh()

    assert observation.status == "unavailable"
    (diagnostic,) = observation.diagnostics
    assert diagnostic.code == "markdown-io"
    assert f"'{tmp_path.resolve() / 'loop'}'" in diagnostic.message


if __name__ == "__main__":
    unittest.main()

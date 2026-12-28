"""The hint that names the cause of a GitHub authentication failure."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.core.worktree_paths import LinkedWorktree
from dashpot.github.authentication import (
    CREDENTIALS_GUIDE,
    authentication_hint,
    credential_failure,
    diagnostic_text,
    explain_authentication_failure,
)
from dashpot.github.github import GitHubRequestError
from dashpot.issues.issue_sources import IssueSourceRefreshError

GH_TOKEN = "gho_first-fake-token"
GITHUB_TOKEN = "ghp_second-fake-token"
MAIN = Path("/repo")
OUTSIDE = LinkedWorktree(Path("/repo.worktrees/topic"), MAIN, listed=True)


@pytest.mark.parametrize(
    ("credential", "environ", "fact"),
    [
        (
            "missing",
            {},
            "neither GH_TOKEN nor GITHUB_TOKEN is set for this command, "
            "and gh has no stored login in ~/.config/gh",
        ),
        (
            # gh reads an empty value as unset.
            "missing",
            {"GH_TOKEN": "", "GITHUB_TOKEN": "", "GH_CONFIG_DIR": ""},
            "neither GH_TOKEN nor GITHUB_TOKEN is set for this command, "
            "and gh has no stored login in ~/.config/gh",
        ),
        (
            "missing",
            {"GH_CONFIG_DIR": "/stores/empty", "XDG_CONFIG_HOME": "/xdg"},
            "neither GH_TOKEN nor GITHUB_TOKEN is set for this command, "
            "and gh has no stored login in /stores/empty",
        ),
        (
            "missing",
            {"GITHUB_TOKEN": GITHUB_TOKEN},
            "gh found no credential, although GITHUB_TOKEN is set for this command",
        ),
        (
            "rejected",
            {"GH_TOKEN": GH_TOKEN, "GITHUB_TOKEN": GITHUB_TOKEN},
            "GitHub rejected the token in GH_TOKEN, which gh uses before "
            "GITHUB_TOKEN and any stored login",
        ),
        (
            "rejected",
            {"GH_TOKEN": "", "GITHUB_TOKEN": GITHUB_TOKEN},
            "GitHub rejected the token in GITHUB_TOKEN, which gh uses before "
            "any stored login",
        ),
        (
            "rejected",
            {"XDG_CONFIG_HOME": "/xdg/"},
            "GitHub rejected gh's stored login in /xdg/gh, "
            "which `gh auth status` describes",
        ),
        (
            # A GitHub Enterprise Server has variables of its own.
            "rejected",
            {
                "GH_HOST": "github.corp.example",
                "GH_TOKEN": GH_TOKEN,
                "GITHUB_ENTERPRISE_TOKEN": GITHUB_TOKEN,
            },
            "GitHub rejected the token in GITHUB_ENTERPRISE_TOKEN, which gh uses "
            "before any stored login",
        ),
        (
            # gh sends a request to a host it is given even without a login.
            "rejected",
            {"GH_HOST": "github.corp.example"},
            "neither GH_ENTERPRISE_TOKEN nor GITHUB_ENTERPRISE_TOKEN is set for this "
            "command, and GitHub rejected gh's request; `gh auth status` describes "
            "any stored login in ~/.config/gh",
        ),
        (
            "rejected",
            {"GH_HOST": "Tenant.GHE.com", "GITHUB_TOKEN": GITHUB_TOKEN},
            "GitHub rejected the token in GITHUB_TOKEN, which gh uses before "
            "any stored login",
        ),
        (
            "unsent",
            {"GH_CONFIG_DIR": "/stores/locked"},
            "neither GH_TOKEN nor GITHUB_TOKEN is set for this command, and gh sent "
            "its request without a token: its stored login in /stores/locked is "
            "missing or cannot be read, as when the keyring is locked; unlock the "
            "keyring, or run `gh auth login`",
        ),
        (
            "unsent",
            {"GITHUB_TOKEN": GITHUB_TOKEN},
            "gh sent its request without a token, although GITHUB_TOKEN is set for "
            "this command",
        ),
        (
            None,
            {"GH_TOKEN": GH_TOKEN},
            "gh uses the token in GH_TOKEN before GITHUB_TOKEN and any stored login",
        ),
        (
            None,
            {},
            "neither GH_TOKEN nor GITHUB_TOKEN is set for this command, "
            "so gh uses any stored login in ~/.config/gh",
        ),
    ],
)
def test_the_hint_names_the_source_and_the_cause(credential, environ, fact):
    hint = authentication_hint(credential=credential, environ=environ, linked=None)

    assert hint == f"{fact}; {CREDENTIALS_GUIDE}"
    assert GH_TOKEN not in hint
    assert GITHUB_TOKEN not in hint


@pytest.mark.parametrize(
    ("linked", "fact"),
    [
        (
            OUTSIDE,
            "this command runs in the linked Worktree /repo.worktrees/topic, where a "
            "credential scoped to the main checkout's directory does not apply by itself",
        ),
        (
            # A directory-scoped credential reaches a Worktree nested inside.
            LinkedWorktree(MAIN / ".claude/worktrees/topic", MAIN, listed=True),
            "this command runs in the linked Worktree /repo/.claude/worktrees/topic",
        ),
        (
            LinkedWorktree(Path("/pool/topic"), None, listed=True),
            "this command runs in the linked Worktree /pool/topic",
        ),
    ],
)
def test_the_hint_names_a_linked_worktree(linked, fact):
    hint = authentication_hint(credential="missing", environ={}, linked=linked)

    assert hint.split("; ")[1:] == [fact, CREDENTIALS_GUIDE]


def test_an_explained_failure_is_one_line_opening_with_gh_s_own_words():
    failure = GitHubRequestError(
        "github-authentication",
        "please run:  gh auth login\nAlternatively, populate GH_TOKEN.",
        credential="missing",
    )

    text = explain_authentication_failure(
        failure, environ={"GH_CONFIG_DIR": "/odd\nstore"}, linked=OUTSIDE
    )

    assert "\n" not in text
    assert text.startswith(
        "please run: gh auth login Alternatively, populate GH_TOKEN; neither "
    )
    assert "in /odd store; " in text


def test_the_credential_is_read_through_the_errors_raised_from_the_gateway_s():
    cause = GitHubRequestError("github-authentication", "401", credential="rejected")
    outer = IssueSourceRefreshError("github-authentication", "401")
    outer.__cause__ = cause

    assert credential_failure(outer) == "rejected"
    assert credential_failure(IssueSourceRefreshError("x", "y")) is None


def test_a_diagnostic_s_text_changes_only_for_an_authentication_failure():
    environ = {"GH_TOKEN": GH_TOKEN}
    for other in (
        GitHubRequestError("github-network", "error\nconnecting"),
        OSError("disk"),
        OSError(),
    ):
        assert diagnostic_text(other, environ=environ) == str(other)

    refused = GitHubRequestError(
        "github-authentication", "Bad credentials", credential="rejected"
    )
    assert diagnostic_text(refused, environ=environ) == (
        "Bad credentials; GitHub rejected the token in GH_TOKEN, which gh uses "
        f"before GITHUB_TOKEN and any stored login; {CREDENTIALS_GUIDE}"
    )


def test_the_guide_s_link_names_a_section_the_repository_still_has():
    # No documentation gate reads a link inside a string.
    guide = Path(__file__).resolve().parents[1] / "docs" / "installation.md"

    assert "\n### Credentials in a linked Worktree\n" in guide.read_text()
    assert CREDENTIALS_GUIDE.endswith(
        "/docs/installation.md#credentials-in-a-linked-worktree"
    )

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.core.git import Git, GitError, last_stderr_line
from dashpot.core.urls import url_without_credentials, without_credentials
from factories import SequenceRunner, completed

# Made up, in two halves no other word here holds.
SECRET = "s3cr3t-t0ken"


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (f"https://alice:{SECRET}@host/r.git", "https://host/r.git"),
        (f"https://{SECRET}@host/r.git", "https://host/r.git"),
        (f"https://{SECRET}:x-oauth-basic@host/r.git", "https://host/r.git"),
        (f"https://{SECRET}:@host:8443/r.git", "https://host:8443/r.git"),
        (f"HTTP://a:{SECRET}@[::1]:80/r", "HTTP://[::1]:80/r"),
        (f"ssh://git:{SECRET}@host:22/r", "ssh://git@host:22/r"),
        (f"helper::https://a:{SECRET}@host/r", "helper::https://host/r"),
        (f"file://a:{SECRET}@localhost/r", "file://localhost/r"),
        # Where the password ends is a guess, so all up to the last @ goes.
        (f"https://a:x@{SECRET}@host/r", "https://host/r"),
        (f"https://a:x/{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:x@y/{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:{SECRET}@host/@scope/r", "https://***@scope/r"),
        (f"https://me@example.com:{SECRET}/x@host/r.git", "https://***@host/r.git"),
        (f"https://x@y:{SECRET}?z@host/r", "https://***@host/r"),
        (f"https://a:{SECRET}://x@host/r", "https://***@host/r"),
        (f"https://a:#{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:?{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:12#{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:12?{SECRET}@host/r", "https://***@host/r"),
        (f"https://x#{SECRET}@host/r", "https://***@host/r"),
        (f"push to https://me@x.com:x {SECRET}@host/r", "push to https://***@host/r"),
        (f"fatal: bad 'https://a:x {SECRET}@host/r'", "fatal: bad 'https://host/r'"),
        (f"no push to https://a:x {SECRET}@host/r", "no push to https://***@host/r"),
        # Git's own words, as Git 2.55 writes them.
        (
            f"error: missing value for 'url.https://a:{SECRET}@host/.insteadof'",
            "error: missing value for 'url.https://host/.insteadof'",
        ),
        (
            f"fatal: unable to look up a:{SECRET}@host:1 (port 9418) (unknown)",
            "fatal: unable to look up host:1 (port 9418) (unknown)",
        ),
        (
            f"fatal: unable to connect to a:{SECRET}@host:\nhost[0]: refused",
            "fatal: unable to connect to host:\nhost[0]: refused",
        ),
        (
            f"a:{SECRET}@host: Permission denied (publickey).",
            "host: Permission denied (publickey).",
        ),
        (
            f"https://host/r,https://a:{SECRET}@other/r",
            "https://host/r,https://other/r",
        ),
    ],
)
def test_no_credential_of_a_url_is_shown(text: str, shown: str) -> None:
    assert without_credentials(text) == shown
    # An error's text can pass twice.
    assert without_credentials(shown) == shown
    assert SECRET not in shown


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        (f"https://a:x {SECRET}@host/r", "https://host/r"),
        (f"https://a b:12 {SECRET}@host/r", "https://host/r"),
        (f"https://a:x /{SECRET}@host/r", "https://***@host/r"),
        (f"https://a:12://{SECRET} x@host/r", "https://***@host/r"),
        (f"ssh://git:x {SECRET}@host/a b", "ssh://git@host/a b"),
        ("https://host:8443/a b/p@x.git", "https://host:8443/a b/p@x.git"),
        ("/srv/a b@c.git", "/srv/a b@c.git"),
        ("git@host:a b.git", "git@host:a b.git"),
    ],
)
def test_one_whole_url_may_hold_whitespace(url: str, shown: str) -> None:
    assert url_without_credentials(url) == shown
    assert url_without_credentials(shown) == shown


def test_a_long_unbroken_line_is_read_in_linear_time() -> None:
    line = "a" * 200_000
    assert without_credentials(line) == line
    assert without_credentials(f"x://{line}") == f"x://{line}"


@pytest.mark.parametrize(
    "text",
    [
        "git@github.com:example/project.git",
        "ssh://git@github.com/example/project.git",
        "https://github.com/example/project.git",
        "https://host:8443/team/p@x.git",
        "https://[::1]:8443/p@x.git",
        "fatal: unable to access 'https://host/p@x/': no route",
        "/srv/repos/a@b:c@d.git",
        "../a@b.git",
        "host:team/p@x.git",
        "fatal: 'docs/a@b.md' is not in HEAD:docs/a@b.md",
        "Author: Example <me@example.com>",
        "pushed to https://host:8443, mail me@example.com",
        "https://host: refused, mail me@example.com",
        "'https://host/r' and 'me@example.com'",
        "HEAD:a@b.md",
        "! [rejected]        (delete) -> feat (stale info)",
        "git@github.com: Permission denied (publickey).",
        "ssh://git@github.com: Permission denied (publickey).",
        "",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert without_credentials(text) == text


def test_a_git_error_never_holds_a_credential() -> None:
    url = f"https://alice:{SECRET}@host/r"
    runner = SequenceRunner(
        completed(stderr=f"fatal: bad '{url}'\n", returncode=128),
    )
    with pytest.raises(GitError) as caught:
        Git(Path("/repo"), runner=runner).text("fetch", url)

    error = caught.value
    assert error.detail == error.stderr.strip() == "fatal: bad 'https://host/r'"
    assert str(error) == (
        "git fetch https://host/r failed: fatal: bad 'https://host/r'"
    )
    assert error.argv == ("fetch", url)
    given = GitError(("x",), Path("/repo"), detail=f"no {url}")
    assert given.detail == "no https://host/r"
    assert last_stderr_line(f"noise\nfatal: {url}\n") == "fatal: https://host/r"

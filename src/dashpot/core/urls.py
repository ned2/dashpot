"""Take the credential out of a remote's URL before anybody is shown it."""

from __future__ import annotations

import re

_SCHEME = "[A-Za-z0-9+.-]"
# One URL in a text, up to whitespace or the next URL's own scheme. A ``:``
# before what looks like a scheme makes it part of a password.
_URL = re.compile(
    rf"(?<!{_SCHEME})(?P<scheme>{_SCHEME}+)://"
    rf"(?P<rest>(?:(?!(?<![:A-Za-z0-9+.-]){_SCHEME}+://)\S)*)"
)
# One in single quotes, as Git writes most, where whitespace does not end it.
_QUOTED_URL = re.compile(rf"(?<=')(?P<scheme>{_SCHEME}+)://(?P<rest>[^'\n]*)(?=')")
# ``user:password`` with whitespace in the password: no host and port reads so.
_SPACED = re.compile(
    rf"(?<!{_SCHEME})(?P<scheme>{_SCHEME}+)://"
    r"[^\s/?#:\[]+:(?=\d*[^\s\d/?#'\":,.)])[^\s@]*[^\S\n][^@\n]*@"
)
# A host with at most a port, or an IPv6 address.
_HOST = re.compile(r"(?:\[[^]]*\]|[^:]*)(?::\d*)?")
# ``user:password@`` with no scheme before it: where Git names a ``git://``
# host that it cannot reach, and where SSH names the login that was refused.
_BARE_USER = re.compile(
    r"(?<=look up )[^\s/:@]+:\S*@|(?<=connect to )[^\s/:@]+:\S*@"
    r"|^[^\s/:@]+:(?!//)\S*@(?=[^\s:@]+: )",
    re.MULTILINE,
)
_SSH_SCHEMES = frozenset({"ssh", "git+ssh", "ssh+git"})
# Stands for what was hidden where the end of a credential is not certain, so
# that what follows is not read as the whole host.
_HIDDEN = "***"


def without_credentials(text: str) -> str:
    """``text``, such as Git's words, with the credential of every URL in it left out.

    Each URL is shown as :func:`url_without_credentials` shows it. Where one
    that holds whitespace ends in a text is a guess, which can show part of a
    password Git could not have used.
    """
    text = _QUOTED_URL.sub(_shown, text)
    text = _SPACED.sub(rf"\g<scheme>://{_HIDDEN}@", text)
    return _BARE_USER.sub("", _URL.sub(_shown, text))


def url_without_credentials(url: str) -> str:
    """One whole URL, which may hold whitespace, with its credential left out.

    A user without a password can itself be a token, so the whole userinfo
    goes, as Git leaves it out of most of its own messages. SSH authenticates
    by key and its user says which account is reached, so there only a
    password goes.

    A password may hold an unescaped ``/`` or ``@``, and then where it ends is
    a guess. Everything up to the last ``@`` is hidden there, which can take
    the host with it. What reads as a host, with at most a port, before a
    ``/`` is taken as one, as Git takes it, and an ``@`` after it as a path's.
    """
    scheme, separator, rest = url.partition("://")
    return f"{scheme}://{_without_userinfo(scheme, rest)}" if separator else url


def _shown(found: re.Match[str]) -> str:
    scheme, rest = found["scheme"], found["rest"]
    return f"{scheme}://{_without_userinfo(scheme, rest)}"


def _without_userinfo(scheme: str, rest: str) -> str:
    """What follows ``scheme://``, without the credential it starts with."""
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    user, separator, host = authority.rpartition("@")
    if user == _HIDDEN:  # Hidden by an earlier pass over the same words.
        return rest
    last = rest.rfind("@")
    if last >= len(authority):
        # An ``@`` further on: a path's, or still a password's.
        in_path = (
            rest[len(authority)] == "/"
            and ":" not in user
            and _HOST.fullmatch(host) is not None
        )
        if not in_path:
            return f"{_HIDDEN}@{rest[last + 1 :]}"
    if not separator:
        return rest
    kept = f"{user.partition(':')[0]}@" if scheme.lower() in _SSH_SCHEMES else ""
    return f"{kept}{rest[len(user) + 1 :]}"

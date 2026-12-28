"""Name the cause of a GitHub authentication failure, never a credential's value.

``gh`` says what went wrong in its own words, which leave out the usual
cause: a credential that belongs to another directory or another process.
The hint built here adds the facts that need no secret: which source ``gh``
took its credential from, by name, and whether that credential was missing,
could not be read, or was rejected.
"""

from __future__ import annotations

from collections.abc import Mapping

from ..core.errors import failure_text
from ..core.worktree_paths import LinkedWorktree, is_within
from .github import AUTHENTICATION, CredentialFailure, GitHubRequestError

# What ``gh`` reads a token from, in its order of precedence
# (``gh help environment``): the first pair for a host GitHub runs, the second
# for a GitHub Enterprise Server. It treats an empty value as unset.
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN")
ENTERPRISE_TOKEN_VARIABLES = ("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
DEFAULT_HOST = "github.com"
_GITHUB_HOSTS = (DEFAULT_HOST, "ghe.com", "github.localhost")
CREDENTIALS_GUIDE = (
    'see "Credentials in a linked Worktree": '
    "https://github.com/ned2/dashpot/blob/main/docs/installation.md"
    "#credentials-in-a-linked-worktree"
)


def github_host(environ: Mapping[str, str]) -> str:
    """The host ``gh`` asks: ``GH_HOST``, unless it is unset or empty."""
    return environ.get("GH_HOST") or DEFAULT_HOST


def diagnostic_text(exc: BaseException, *, environ: Mapping[str, str]) -> str:
    """A failure's own text, with the hint when GitHub authentication failed.

    For a Diagnostic, which never names a linked Worktree: the hint's facts
    are the environment's alone.
    """
    if getattr(exc, "code", None) != AUTHENTICATION:
        return str(exc)
    return explain_authentication_failure(exc, environ=environ)


def explain_authentication_failure(
    exc: BaseException,
    *,
    environ: Mapping[str, str],
    linked: LinkedWorktree | None = None,
) -> str:
    """The failure's own text and the hint naming its cause, on one line."""
    hint = authentication_hint(
        credential=credential_failure(exc), environ=environ, linked=linked
    )
    # ``gh`` spreads its advice over two lines, and a path may hold a newline.
    text = " ".join(failure_text(exc).split()).rstrip(".")
    return f"{text}; {' '.join(hint.split())}"


def credential_failure(exc: BaseException) -> CredentialFailure | None:
    """What the GitHub request behind an error said of the credential, if anything.

    An Issue Source raises its own error from the gateway's, so the answer is
    read along the chain of causes.
    """
    link: BaseException | None = exc
    while link is not None:
        if isinstance(link, GitHubRequestError) and link.credential is not None:
            return link.credential
        link = link.__cause__
    return None


def authentication_hint(
    *,
    credential: CredentialFailure | None,
    environ: Mapping[str, str],
    linked: LinkedWorktree | None,
) -> str:
    """Name the credential source ``gh`` used, what was wrong with it, and the guide.

    ``credential`` is ``None`` when the failure did not say what was wrong;
    the hint then names the source alone. The text holds the names of
    variables and the path of ``gh``'s configuration directory, never a
    token.
    """
    facts = [_source_fact(credential, environ)]
    if linked is not None and linked.listed:
        facts.append(_worktree_fact(linked))
    facts.append(CREDENTIALS_GUIDE)
    return "; ".join(facts)


def _source_fact(
    credential: CredentialFailure | None, environ: Mapping[str, str]
) -> str:
    variables = _token_variables(environ)
    variable = next((name for name in variables if environ.get(name)), None)
    directory = _configuration_directory(environ)
    if variable is None:
        unset = f"neither {' nor '.join(variables)} is set for this command"
        if credential == "missing":
            return f"{unset}, and gh has no stored login in {directory}"
        if credential == "unsent":
            return (
                f"{unset}, and gh sent its request without a token: its stored "
                f"login in {directory} is missing or cannot be read, as when the "
                "keyring is locked; unlock the keyring, or run `gh auth login`"
            )
        if credential == "rejected" and environ.get("GH_HOST"):
            # With a host named, gh sends its request even without a login.
            return (
                f"{unset}, and GitHub rejected gh's request; "
                f"`gh auth status` describes any stored login in {directory}"
            )
        if credential == "rejected":
            return (
                f"GitHub rejected gh's stored login in {directory}, "
                "which `gh auth status` describes"
            )
        return f"{unset}, so gh uses any stored login in {directory}"
    if credential == "missing":
        # A ``gh`` wrapper can drop the variable this command was given.
        return f"gh found no credential, although {variable} is set for this command"
    if credential == "unsent":
        return (
            "gh sent its request without a token, "
            f"although {variable} is set for this command"
        )
    outranked = variables[variables.index(variable) + 1 :]
    before = " and ".join([*outranked, "any stored login"])
    if credential == "rejected":
        return f"GitHub rejected the token in {variable}, which gh uses before {before}"
    return f"gh uses the token in {variable} before {before}"


def _token_variables(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The variables ``gh`` reads for the host ``GH_HOST`` selects."""
    host = github_host(environ).casefold()
    if any(host == known or host.endswith(f".{known}") for known in _GITHUB_HOSTS):
        return TOKEN_VARIABLES
    return ENTERPRISE_TOKEN_VARIABLES


def _configuration_directory(environ: Mapping[str, str]) -> str:
    """Where ``gh`` keeps its stored login, resolved as ``gh`` resolves it."""
    if directory := environ.get("GH_CONFIG_DIR"):
        return directory
    if parent := environ.get("XDG_CONFIG_HOME"):
        return f"{parent.rstrip('/')}/gh"
    return "~/.config/gh"


def _worktree_fact(linked: LinkedWorktree) -> str:
    fact = f"this command runs in the linked Worktree {linked.worktree}"
    main = linked.main_worktree
    if main is None or is_within(linked.worktree, main):
        # A bare Repository has no main checkout to scope a credential to, and
        # a directory-scoped one does reach a Worktree nested inside it.
        return fact
    return (
        f"{fact}, where a credential scoped to the main checkout's directory "
        "does not apply by itself"
    )

"""Choose the language server to ask, and say which may not run, and why.

A program in a checkout is whatever the checkout makes it, so running one lets a
Repository run its own code, as some servers do wherever they are installed. Each
may run only once a person has said that the Repository is trusted
([ADR 0297](../../../docs/adr/0297-trust-a-repository-before-running-its-own-programs.md)).
What is here asks nobody and shows nothing.
"""

from __future__ import annotations

import os
import shlex
import shutil
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from .git import checkout_git, project_checkouts
from .language import Language, ServerProgram
from .languages import LANGUAGES
from .model import CodeMapError, PassedOver
from .places import owners_of, search_path, shown_path
from .trust import TRUSTED, Trust, trust_of


@dataclass(frozen=True, slots=True)
class Program:
    """One language server on this machine."""

    server: ServerProgram
    path: Path
    # A checkout of each Repository that has to be trusted before this may run.
    owners: tuple[Path, ...] = ()
    # Whether it is a project's own, rather than one the person installed.
    is_own: bool = False
    # Those of the owners that are not trusted.
    lacking: tuple[Path, ...] = ()

    @property
    def command(self) -> tuple[str, ...]:
        """What starts it."""
        return str(self.path), *self.server.command[1:]


@dataclass(frozen=True, slots=True)
class Choice:
    """The server to ask, and those that would come first if they might run."""

    language: Language
    program: Program | None
    withheld: tuple[Program, ...] = ()
    # The checkout whose Repository is not trusted, and why that is.
    untrusted: Path | None = None
    trust: Trust = TRUSTED
    # The ``PATH`` to start the program with, which has nothing of a checkout whose
    # Repository is not trusted.
    search_path: str = os.devnull

    @property
    def can_ask(self) -> bool:
        """Whether nothing can be done unless a person gives trust, and one may."""
        return self.program is None and bool(self.withheld) and self.trust.is_open

    def required(self, root: Path) -> Program:
        """The program to start, or an error that says why there is none."""
        if self.program is None:
            raise no_server_error(self, root)
        return self.program

    def passed_over(self, root: Path) -> PassedOver | None:
        """The project's own servers that were not used, where another was."""
        own = tuple(_shown(one, root) for one in self.withheld if one.is_own)
        if self.program is None or not own:
            return None
        return PassedOver(own, self.trust.reason)


def server_for(root: Path, language: Language, timeout: float) -> Choice:
    """Which language server may run for a checkout now, and which may not and why.

    It asks nobody and writes nothing. Whatever starts a server for a checkout
    gets it here, and gives it the choice's ``search_path``.
    """
    git = checkout_git(root, timeout)
    checkouts = project_checkouts(root, git)
    return choose_server(language, root, checkouts, lambda one: trust_of(one, git))


def choose_server(
    language: Language,
    root: Path,
    checkouts: Collection[Path],
    trust_of: Callable[[Path], Trust],
) -> Choice:
    """Choose a server for a checkout: the project's own first, where it may run.

    ``checkouts`` are those whose programs are a project's own. ``trust_of`` says
    whether the Repository of one may run its code, and is asked only where a
    program depends on it.
    """
    known: dict[Path, Trust] = {}
    withheld: list[Program] = []
    untrusted: Path | None = None
    for program in _programs(language, root, {root, *checkouts}):
        for owner in program.owners:
            if owner not in known:
                known[owner] = trust_of(owner)
        lacking = tuple(one for one in program.owners if not known[one].is_given)
        if not lacking:
            break
        withheld.append(replace(program, lacking=lacking))
        untrusted = untrusted or lacking[0]
    else:
        program = None
    trusted = [one for one, trust in known.items() if trust.is_given]
    return Choice(
        language,
        program,
        tuple(withheld),
        untrusted,
        TRUSTED if untrusted is None else known[untrusted],
        search_path(root, {root, *checkouts}, (language,), allowed=trusted),
    )


def find_program(
    name: str, root: Path, checkouts: Collection[Path]
) -> tuple[Path | None, Path | None]:
    """A person's own program on ``PATH``, and a project's that was passed over for it.

    What is a project's own is told as it is for a language server. Trust has no
    part in it: this is for what a person chose themselves, such as an editor.
    """
    passed_over = None
    for found, owners in _named(name, _on_path(), root, {root, *checkouts}, LANGUAGES):
        if not owners:
            return found, passed_over
        passed_over = passed_over or found
    return None, passed_over


def trust_question(choice: Choice) -> str:
    """What to ask a person before a Repository's own code may run.

    It ends where the answer goes, which whoever asks it says how to give.
    """
    width = max(len(one.server.name) for one in choice.withheld)
    return "\n".join(
        [
            f"The Code Map needs a {choice.language.name} language server. What it "
            "found can run this project's own code:",
            *(
                f"  {one.server.name:{width}}  {shown_path(one.path)}"
                f"{_besides(one, choice)}"
                for one in choice.withheld
            ),
            f"Trust the Repository at {shown_path(choice.untrusted or '')}?",
            "Any of these may then run, and so may any that the project has later. "
            "That covers all its Worktrees and every Branch, a stranger's that you "
            "check out included. `dashpot trust remove` takes it back.",
        ]
    )


def no_server_error(choice: Choice, root: Path) -> CodeMapError:
    """Why no server can be asked, and what a person can do about it."""
    best = choice.language.servers[0]
    install = f"install {best.name} with `{best.install}`"
    if not choice.withheld:
        names = " or ".join(one.name for one in choice.language.servers)
        return CodeMapError(f"no {names} was found; {install}")
    found = " and ".join(
        f"{_shown(one, root)}{_besides(one, choice)}" for one in choice.withheld
    )
    return CodeMapError(
        f"{found} can run this project's own code, as can any that it has later, and "
        f"the Repository is not trusted: {choice.trust.reason}. To allow that, run "
        f"`dashpot trust add {shlex.quote(str(choice.untrusted))}`; to do without, "
        f"{install}"
    )


def _besides(program: Program, choice: Choice) -> str:
    """What else has to be trusted before a program may run."""
    others = [shown_path(one) for one in program.lacking if one != choice.untrusted]
    return f" (once {' and '.join(others)} is trusted too)" if others else ""


def _shown(program: Program, root: Path) -> str:
    path = program.path
    return str(path.relative_to(root) if path.is_relative_to(root) else path)


def _programs(
    language: Language, root: Path, checkouts: Collection[Path]
) -> Iterator[Program]:
    """Each server there is, the project's own first, and of each kind the best first."""
    places = [root / language.own_programs]
    places += _on_path()
    own: list[Program] = []
    others: list[Program] = []
    for server in language.servers:
        found = {
            one.path: one for one in _found(language, server, places, root, checkouts)
        }.values()
        own += [one for one in found if one.is_own]
        # Any after the first could run no sooner.
        others += [one for one in found if not one.is_own][:1]
    yield from own
    yield from others


def _found(
    language: Language,
    server: ServerProgram,
    places: Iterable[Path],
    root: Path,
    checkouts: Collection[Path],
) -> Iterator[Program]:
    name = server.command[0]
    for found, owners in _named(name, places, root, checkouts, (language,)):
        is_own = bool(owners)
        if server.runs_the_project:
            owners[root] = None
        yield Program(server, found, tuple(owners), is_own)


def _on_path() -> list[Path]:
    return [Path(entry or ".").absolute() for entry in os.get_exec_path()]


def _named(
    name: str,
    places: Iterable[Path],
    root: Path,
    checkouts: Collection[Path],
    languages: Collection[Language],
) -> Iterator[tuple[Path, dict[Path, None]]]:
    """Each program of a name in some places, and the checkouts that it is of."""
    for place in places:
        found = shutil.which(name, path=str(place))
        if found is not None:
            yield Path(found), owners_of(Path(found), root, checkouts, languages)

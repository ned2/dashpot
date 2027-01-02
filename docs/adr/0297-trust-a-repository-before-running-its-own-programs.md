---
status: accepted
date: 2027-01-02
---

# Trust a Repository before running its own programs

The Code Map asks a language server what calls what
([ADR 0270](0270-show-how-a-checkouts-code-fits-together-beside-its-declared-work.md)),
and until now only one that the person had installed. A project often pins its own, and
its answers are then the ones the project is checked with. But a program inside a
checkout is whatever the checkout makes it, and a person looks at Repositories they
have no reason to trust. An agent's Worktree can hold a stranger's Branch.

Some servers also run a project's code wherever they are installed. In throwaway
projects, each with planted programs and settings, and traced with `strace` on Linux:

| Program | What the project can make it run |
| --- | --- |
| ty 1.5.0 | Nothing, as Dashpot starts it. By itself it can be made to run uv, which ADR 0270's correction stops. |
| basedpyright 1.40.2 | The Python of the project's `.venv`, three times at each start, to ask where its packages are. Nothing has to be activated or set. |
| ruff 0.17.8, as `ruff analyze graph` | Nothing. |

None of them used the network, or wrote in the checkout. basedpyright ran no Python of
the project's when its client named another one, but it then does not see the packages
the project has, and no list of the other ways in is known to be complete.

## Decision

**A Repository's own programs run only once a person has said that it is trusted.** So
does any program that runs the project's code, as basedpyright does, whoever installed
it. Trust is for the whole Repository: all its Worktrees, every Branch, and every
program it has now or later. An answer for one file would say less than it seems to,
since that file can run any other. What is asked says all this, and names each server
found that would run before one of the person's own of its kind.

**The best server that may run is asked.** For a trusted Repository that is the
project's ty, then its basedpyright, then the person's ty, then theirs of basedpyright.
For any other it is the person's ty. Each Function Map names the server that answered,
and where a project's own was passed over for a person's, it says so and why. Nothing is
asked of a person whose own ty will do.

**`dashpot map` asks only where nothing can answer without trust, and only at a
terminal.** A yes or a no that is typed is kept, and anything else is no answer.
Elsewhere the command refuses, and names `dashpot trust add`. `dashpot trust remove`
takes either answer back, and `dashpot trust list` shows them all. Neither `list` nor
any lookup writes. An answer typed at `dashpot map` is recorded as the outcome of a
management command, as one given by `dashpot trust` is. These commands have no `--json`
or `--dry-run`, unlike others that change something: each changes one answer that it
names.

**The answer is the person's, in their own state directory.** It is never in the
checkout, where the Repository could give it. Each is a file under `trust/` in the
directory that `XDG_STATE_HOME` sets.

**A Repository is known by its shared Git directory: where it is, and that it is still
the same directory.** Its path alone would give the answer to whatever is cloned there
next, and its inode alone can be used again. So the inode is kept together with those
of the entries in it and when each last changed, which no program can set. Some entry
stays as it was through ordinary work, and one made later has none of them. A Repository
that was copied, moved or made again is asked about again. So is one where every entry
has changed.

**Git has to list the checkout as one of that Repository's Worktrees.** Any directory
can hold a `.git` file that names a trusted Repository. A submodule is a Repository of
its own, and its superproject's answer is not for it. Nor is any answer for a clone
inside the checkout it was given for: a program is of the innermost checkout that it is
in. One that is of two Repositories needs the trust of both. Git does not say which
checkout is that of a Git directory kept apart by `--separate-git-dir`. So trust for
such a Repository has to be given in that checkout, and then holds in its linked
Worktrees too.

**Whatever cannot be told is no trust, and says why.** That holds for a file that cannot
be read, a record from a newer Dashpot, a Git failure and a state directory that is
closed.

**Whether a program may run is decided in one place, apart from asking.** `server_for`
in `codeflow/programs.py` chooses the server and says which were withheld and why, and
whatever starts one gets it there. It shows nothing and asks nobody. The question is
worded beside it, so that another surface can ask the same. An open map gets its server
there at each start, so trust that is taken back holds from the next one. It does not
stop the server that is running, which has already run what it runs. The question comes
before the map opens, and the map never asks.

**An editor is under the same rule for what is a project's own, and not under trust.**
`v` in the map passes over the project's programs on `PATH` always
([ADR 0301](0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md)).

**Nothing of the checkout's runs while that is decided.** That includes Git, which an
activated environment or a relative place on `PATH` can give a checkout its own one of.
So the checkouts around the file, and the other Worktrees of their Repositories, are
first told by reading files. Every Git command of `dashpot map` and `dashpot trust` then
gets a `PATH` without the places that are theirs. A Repository's configuration can also
name a program as `core.fsmonitor`, which Git 2.55.0 ran to list the files of the
checkout, and of a superproject to say that a submodule is in it. Those commands turn it
off. Git's other commands in Dashpot do neither yet.

**A language server gets such a `PATH` too**, since one can be a script that looks for
its interpreter there. It keeps the places of a Repository that is trusted, where that
was asked about. Each place is made absolute, as a server starts in the checkout.

**Trust does not turn on what Dashpot turns off.** ty's use of uv stays off for a
trusted Repository too: it can change files and use the network, which looking at code
should not do.

## What counts as a project's own

A program is the project's where it, or any link on the way to it, is:

- inside a Worktree of the Repository, or of one that it is a submodule of;
- inside another checkout that this one is in;
- in the environment that `UV_PROJECT_ENVIRONMENT` names; or
- in a Python environment that says it has something installed from one of those
  Worktrees, in a `direct_url.json` or a `.pth` file, as an environment kept elsewhere
  has for the project itself.

A home directory is the person's, also where they keep it in Git, and so is what is in it
and in no other checkout. It is a project only for a file that is in no checkout inside
it. Some keep a bare Repository and its Worktrees together in one
directory that is no checkout itself. What is in that directory is the Repository's.

Some cannot be told from a person's own:

- an environment kept elsewhere for a project that is not installed in it, where that
  variable is not set;
- one that has the project installed from a built wheel or an index;
- what is in a home directory that is itself the project's checkout, as a container
  can have it, for a file in another checkout inside it; and
- the two cases of ADR 0270 where Git does not say where the other checkout is.

A person who puts such an environment on `PATH` has chosen to run what is in it.

## Two servers compared

ty 1.5.0 and basedpyright 1.40.2 were asked for the same Function Maps, of symbols picked
at random from two projects.

| | Dashpot | A second Python project |
| --- | --- | --- |
| Symbols asked about | 499 | 900 |
| With the same Links from both | 465 | 833 |
| Uses of them that both gave | 2446 | 4024 |
| Uses of them that only ty gave | 91 | 1 |
| Uses of them that only basedpyright gave | 0 | 39 |
| Possible Uses, by ty and by basedpyright | 238, 157 | 114, 25 |
| Time for all the maps, by ty and by basedpyright | 138 s, 249 s | 11 s, 47 s |

A use here is one line of one user.

Where they differ:

- **Code after a test ty believes cannot hold.** ty takes what follows for unreachable
  and answers nothing, so a use there is a Possible Use. basedpyright still knows it.
  Most differences are of this kind, and so are most uses that basedpyright shows to be
  of something else.
- **An inherited field.** For one that a class sets and its base declares, ty names the
  nearest class that sets it, and basedpyright the one that declares it, which can be in
  a library.
- **A name in a string**, as in `cast("Order", value)`: ty reads it, and basedpyright
  does not.
- **A pytest fixture.** ty knows a test's parameter for a use of the fixture with that
  name, and basedpyright does not. All 91 uses that only ty gave in Dashpot are of five
  fixtures. Where basedpyright is asked about a decorated function, its map lists such
  parameters among what is not shown.
- **A function kept in a variable and then called.** ty follows the variable to the
  function, and basedpyright stops at the variable.
- **Two calls in Dashpot's tests** that ty could not follow and basedpyright could. The
  maps said so, and why ty could not was not found.

basedpyright answers only for the files that the project's settings take in. Settings
from its client do not change that, but showing it a file does. So Dashpot shows it each
file that has the name before asking, and it then found the calls in all seven settings
that were tried.

## Considered and rejected

- **Trust for one program.** It would have to be asked again at each new version, and
  the program can run anything else in the checkout.
- **Trust for one Branch or commit.** It would be asked at every change, and answered
  without reading.
- **Telling basedpyright of another Python, to run it untrusted.** It answers without
  the project's packages, and one way in that was missed would run a stranger's code.
- **Naming a Repository by its remote's URL.** Anyone can write that URL.
- **Keeping the answer in Git's configuration of the Repository.** What can write in the
  checkout could give it.

## Consequences

- A project that pins ty can be mapped by a person who has none of their own.
- A map of a trusted Repository can change with the server the project pins.
- Trust covers a Branch that is fetched later. A person who checks out strangers' work
  in a trusted Repository lets it run, as running its tests would.
- A Repository on a file system that gives files new inode numbers at each mount is asked
  about again after each.
- TypeScript and Rust add their servers, and say of each whether it runs the project's
  code.

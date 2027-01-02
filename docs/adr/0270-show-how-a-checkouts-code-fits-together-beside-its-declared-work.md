---
status: accepted
date: 2027-01-02
---

# Show how a checkout's code fits together beside its declared work

Corrected on 2027-01-02: passing over a checkout's own programs was not enough. A
project's settings could have ty run uv (`project-manager.project = "uv"`), which
runs the project's build code, writes in the checkout and may use the network. Dashpot
now always starts ty with `TY_UV=off` and as in an `untrustedWorkspace`, whatever
the project or the person has set. The first holds in every ty release tried that can
run uv, from 0.0.64 to 1.5.0, and the second from 0.0.74. Nothing else that a project
can name was found to make ty 1.5.0 run a program. In each
uv release tried from 0.13.7 to 0.14.0 the build code ran. Each of the nine tried from
0.12.10 to 0.13.6 refused what ty 1.5.0 asked of it, and ran none.

Extended on 2027-01-02: a checkout's own server may run once a person trusts its
Repository ([ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md)).
The answer on that is the one thing Dashpot writes for it beside the Event Log.

Dashpot shows declared Issues, Repository state and the Agent Sessions at work.
It says that an agent changed a Worktree, and `d` shows the changed lines
([ADR 0210](0210-review-a-worktrees-changes-on-explicit-key-press.md)). Neither
helps a person understand the code those lines belong to, which agents now write
faster than anyone reads it. The
[survey of existing tools](../research/code-structure-explorers-research.md)
found none that shows, in a terminal, what calls a function and what it uses.

A prototype ([#910](https://github.com/ned2/dashpot/issues/910)) tried it. The
maintainer found it useful enough to build
([#1019](https://github.com/ned2/dashpot/issues/1019)). In two Python projects it
found 271 of 272 links traced by hand.

## Decision

**Dashpot shows the structure of a checkout's code, as the Code Map.** It starts
as `dashpot map FILE:LINE --print`, which prints the calls in and out of one
function, and grows in small steps that each leave something to use. It needs no
Dashpot Project, only a Git checkout. Like all observation it changes nothing in
the checkout, its only write being Dashpot's own Event Log. It is experimental,
and outside the [compatibility contract](0034-publish-an-alpha-with-patch-compatible-interfaces.md),
until the steps of #1019 have landed.

**A language server says what calls what.** Following a call in Python means
inferring types, which Dashpot does not do itself. Servers leave things out,
each in its own way, so what one answers is checked against the syntax:

- A call hierarchy can miss a call that the same server lists among a name's
  references, so both are read.
- A server can count a function that is only passed along, as in
  `partial(run)`, as called. The syntax at the place decides whether it is a
  call.
- A project can leave its tests out of type checking, by directory or by
  pattern, and its calls from tests would then be missing. Dashpot has the
  server take every file back in.

**A call belongs to the code that runs it.** A decorator, a default value, an
annotation and a base class are evaluated where a function or class is defined,
so a call in one is the surrounding code's, not the function's.

**The Code Map may show less than there is, never something false.** It says what
was checked and what was not. Until every kind of use is looked for, finding no
caller is worded as what the server found, never as the function being unused. A
call that cannot be followed, one that stays inside the function, one that leads
to a file that is not read, a file that cannot be read, and a list of files that
Git warns of are all told of.

**The server is the person's to install, and never a checkout's own.** Dashpot
says what is missing and how to install it. A project's `.venv` often holds a ty
of its own, and an activated one puts it on `PATH`. Running it would let a
Repository that is only being looked at run its own code, so Dashpot passes over
any program inside a Worktree of the Repository or of one it is a submodule of,
and any that a link leads to from or through one. To run one will need the person
to trust that Repository first, as ADR 0297 now has it. Two cases are not caught,
since Git does not say where the other checkout is: from a linked Worktree of a
Repository made with `--separate-git-dir`, a program of the main checkout, and
from a linked Worktree of a submodule, one of the superproject.

**A server lives as long as the command.** It is given a time limit for each
answer, and is stopped with everything it started when the command finishes, fails
or is interrupted with Ctrl-C. If Dashpot itself is killed, its server's input
closes, on which ty ends by itself.

## Considered and rejected

- **Text search or syntax alone.** Neither can tell which `run` a call means.
- **An index kept on disk.** It would have to be kept fresh, and would be state
  for what the prototype answered in under a second.
- **Building it into an editor.** The Code Map is for a pane beside any editor,
  and for the dashboard, which knows which Worktree an agent is changing.
- **Merging the prototype.** It was built to answer questions. The Code Map is
  written afresh in reviewed steps, with the prototype's answers to compare
  against.

## Consequences

- Dashpot's scope now includes the code itself. It explains structure only, and
  judges nothing about the code.
- `dashpot map` needs ty, which Dashpot neither requires nor installs.
- ty also reads code that Git ignores, where it is beside code that is not, since
  a tracked file can match an ignore rule. A large ignored directory of Python
  costs time and memory, though nothing in it is shown.
- Calls are only as complete as the code's types let the server be. Code with
  few annotations shows more calls that could not be followed.

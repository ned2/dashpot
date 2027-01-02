---
status: accepted
date: 2027-01-02
---

# Have ruff resolve imports under Dashpot's own settings

The Import Map ([#1019](https://github.com/ned2/dashpot/issues/1019)) needs to
know which file each import of a checkout leads to. `ruff analyze graph` answers
that for a whole checkout in about a second. But it depends on two things that it
cannot know or that the project decides:

- It looks for absolute imports only in the checkout's root and `src`, unless its
  settings name other Import Roots, and it takes a directory without an
  `__init__.py` for no package.
- It reads every `pyproject.toml` and `ruff.toml` it passes, and what those
  extend. A project can leave files out that way, and a `required-version` in any
  directory stops ruff altogether.

It also takes any directory with a `pyproject.toml` for an Import Root, even a
package. And it looks in every Import Root for every file, while Python looks for a
script's neighbours only when it runs that script. Given `examples/requests.py`,
ruff takes each `import requests` of the checkout for that file.

## Decision

**ruff is given a settings file of Dashpot's own, and reads none of the
project's.** It names the guessed Import Roots and the directories that are no
package. It is written to a temporary directory outside the checkout, as a large
checkout has too many of them for a command line.

**The ruff is always the person's own, and no Trust is asked for.** It is chosen as
[ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md) has any other
program of the person's chosen. ruff 0.17.8 was traced here on a checkout with
hostile settings, a `.venv` and programs of its own. It started no program and
opened no connection. It read only Dashpot's settings, the person's own Git ignore
files, and directories and Python files of the checkout. What pytest's `pythonpath`
names outside the checkout is left out for that reason, as ruff would look for files
there. A link that is in the checkout itself is followed, as Python follows it. It
gets a `PATH` without the checkout's places all the same, as the `ruff` a person has
may be a script. A ruff of the project's own is passed over and named in the output,
even in a trusted Repository.

**Dashpot settles an import that may lead to the wrong file.** It reads the import
statements of the file in question, and:

- of several files with the imported name, takes the one Python would find first in
  the Import Roots of the file. Those are its own directory or its package's, for a
  test that of a `conftest.py` above it, what pytest's `pythonpath` names, and the
  checkout's root and `src`;
- takes a name of the standard library for the standard library, unless it is in
  the file's own directory or package's, or where pytest has a test look first;
- failing those, supposes that the program may be run from any directory above the
  file, or a `src` there, for a package or a name of several parts. The nearest is
  taken, as a checkout can hold several projects;
- failing that, supposes that a file that mentions `sys.path` may have any Import
  Root, and that a package beside a `pyproject.toml`, `setup.py` or `setup.cfg`, or
  in a `src` beside one, may be installed. Where several projects have a package of
  the name, nothing tells which is, and none is taken;
- takes any other name for a library's.

The checkout's root and `src` count for every file, since a program is often run
from there. Counting them only for the files directly in them would lose many real
imports, where a library's name on a file there is rare.

**An import that is only supposed is drawn, and named.** Nothing in a checkout tells
how its programs are run or what is installed. Without these links a checkout of
several projects would lose most of its own, and a false one is rare: it takes a
library, or nothing at all, with the name of a directory or package of the checkout.
The nearest package above a file that its project can install is not named, as both
grounds lead to it. Each note has 20 names at most, and counts the rest.

**What is passed over is named,** unless it has a name of the standard library,
and the picture always says that Import Roots are guessed.

**A file that ruff could not read is named, and never shown as importing
nothing.** ruff gives such a file an empty answer or none, and tells of it only in
a warning, so the warnings are read for the files they name. Any other warning is
passed on as it is.

## Considered and rejected

- **The project's own ruff settings.** They are written for linting. Here, the
  scripts that Dashpot's own settings exclude were missing from the prototype's
  map.
- **The project's own ruff, in a trusted Repository.** With Dashpot's settings it
  would answer as the person's does, and choosing it would add a question about Trust
  to a command that needs none.
- **Leaving ruff's links as they are and saying that they are guessed.** A false
  link is worse than a missing one that is named.
- **Asking ruff once for each Import Root.** That is slow where there are many, and
  the file with the import has to be read anyway to tell `import requests` from
  `from examples import requests`.
- **Resolving imports with Python alone.** It would repeat what ruff does, more
  slowly, for every file instead of for the few in doubt.

## Consequences

- The warnings' wording is ruff's, and can change. A line that names no file of
  the checkout is shown whole, so a file is not silently lost.
- ruff 0.8 is the oldest release this was tried with.
- An import that a project's own path settings resolve, other than pytest's
  `pythonpath`, can be missing.

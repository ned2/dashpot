---
status: accepted
date: 2027-01-02
---

# Keep what is particular to a language behind one seam

The Code Map ([ADR 0270](0270-show-how-a-checkouts-code-fits-together-beside-its-declared-work.md))
starts with Python, and TypeScript
([#1020](https://github.com/ned2/dashpot/issues/1020)) and Rust
([#1021](https://github.com/ned2/dashpot/issues/1021)) are to follow. The
prototype read Python first and was made to fit the others later. Where Python's
syntax nodes had reached shared code, that code had to be rewritten, and a rule
added for one language gave another false links.

## Decision

**The `codeflow` package has one seam, `Language`, in `codeflow/language.py`.** A
language says which files are its own, which language server answers for them and
how that is set up. It reads a file into a `Source`: the symbols in it, where
each name is, and which names are called.

**A `Source` holds plain facts about places, never syntax nodes.** Shared code
cannot then depend on one parser's tree, and a file's tree is dropped once it has
been read. The prototype kept every tree, and passed 3 GB on a large checkout.
Only a limited number of files are held at once.

**Only `codeflow/languages.py` names the languages.** Each has a package of its
own under `codeflow`. `tests/test_module_boundaries.py` fails when another shared
module names one.

**`codeflow` imports only `core`.** Mapping code needs no Project, Issue Source or
Agent Session, and `dashpot map` loads none of them. This adds a tenth package to
the layers of [ADR 0042](0042-group-leaf-and-domain-modules-into-subpackages.md),
beside `github`.

**The language server protocol is shared.** Its answers are untrusted input, so
they are Pydantic models
([ADR 0013](0013-adopt-pydantic-models-by-seam.md)). They keep fields Dashpot
does not know, since a server is given back the item it described.

## Considered and rejected

- **Waiting for a second language before drawing the line.** The prototype had
  already read three, and showed where it runs.
- **Language plugins that others install.** Nobody has asked for one, and the
  seam would become a published contract.
- **One parser for every language.** Python's own parser is always there and
  exact for the Python that runs Dashpot, so Python needs no dependency.

## Consequences

- A rule that helps one language belongs in that language's package, or in the
  facts every `Source` gives.
- Adding a language means a package, a line in `languages.py`, and tests.
- Python newer than the one running Dashpot can fail to parse. Such a file is
  named as not read.

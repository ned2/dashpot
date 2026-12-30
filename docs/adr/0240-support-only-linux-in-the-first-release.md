---
status: accepted
date: 2026-12-30
---

# Support only Linux in the first release

[ADR 0034](0034-publish-an-alpha-with-patch-compatible-interfaces.md) targets
Linux x86-64 and Apple Silicon macOS, and makes evidence from a real host of
each a condition of publication. Every implementation gate of the release is
done, but nobody has run the macOS checklist. The harness acceptance runs, too,
have passed on Linux alone. Waiting for macOS would hold back a release that
Linux can carry now, so on 2026-11-03 the maintainer decided to publish without
it ([#5](https://github.com/ned2/dashpot/issues/5#issuecomment-6595817724)).

## Decision

**Dashpot 0.1.0 supports Linux x86-64 only.** The package metadata carries no
macOS classifier, and the README, the package description, the changelog and the
[installation guide](../installation.md#supported-environments) name Linux as
the one supported operating system.

**macOS on Apple Silicon is planned for a later release.** That release waits
for the [macOS checklist](../releasing.md#macos-acceptance) to pass on a real
host. The checklist lives in the release guide, because #5, which held it,
closes once 0.1.0 is published; its results are recorded in
[#911](https://github.com/ned2/dashpot/issues/911). The classifier and the
support claims return with that release.

**Nothing that runs on macOS is removed.** Dashpot keeps its macOS code, and a
release's CI keeps the macOS jobs that
[ADR 0189](0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)
gives it. A person can try Dashpot on macOS, without support.

This amends ADR 0034's platform target and the host evidence its publication
gate requires. Its Python target, as
[ADR 0105](0105-raise-the-python-floor-to-3-13.md) raised it, its Git and gh
targets and its interface guarantees stand. It also amends ADR 0189, which says
that Apple Silicon is a release target and that its host acceptance stays with
#5: both now belong to the later release and #911. ADR 0189's decision on CI
stands.

## Considered options

- **Hold 0.1.0 until macOS passes.** Rejected: it delays Linux for evidence
  that Linux does not need.
- **Publish for both, with macOS marked unverified.** Rejected: ADR 0034 makes
  every claimed combination pass on a real host, and a classifier cannot carry
  the qualification.
- **Drop the macOS CI jobs too.** Rejected: they find real defects, as ADR 0189
  records, and the later release needs that code to keep working.

## Consequences

`uv tool install dashpot` still installs on a Mac, because a classifier only
describes a package. The support table is what tells a person there that it is
unsupported.

A release still waits for its macOS CI jobs, so a failure or a shortage of
runners there can delay a Linux-only release.

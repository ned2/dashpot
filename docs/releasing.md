---
status: living
date: 2026-12-30
---

# Release Dashpot

Publication is an explicit operator action after acceptance. Implementation of
this workflow is not permission to publish. The release policy is
[ADR 0034](adr/0034-publish-an-alpha-with-patch-compatible-interfaces.md). The
first release, 0.1.0, supports Linux only
([ADR 0240](adr/0240-support-only-linux-in-the-first-release.md)); macOS follows
in a later release, once its [checklist](#macos-acceptance) passes.

## One-time publisher setup

The project owner performs the account steps below. No long-lived PyPI token is
stored in GitHub or a checkout.

1. Confirm ownership and eligibility of the `dashpot` project name on PyPI and
   TestPyPI. A missing public project page does not establish name availability.
2. Create GitHub environments named `pypi` and `testpypi` in `ned2/dashpot`.
   Require reviewer approval for each. Restrict `pypi` deployments to version
   tags and `testpypi` to `main`. Protect release tags against replacement.
3. In each package index account, configure a pending Trusted Publisher with
   project `dashpot`, owner `ned2`, repository `dashpot`, workflow filename
   `release.yml`, and the matching environment name. Pending publishers do not
   reserve names. The first successful upload creates the project.
4. Verify the environment protections before dispatching a publication. They
   are account configuration, not settings the workflow can create safely on
   the operator's behalf.

See [PyPI's pending-publisher instructions](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
and [publisher fields](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).
The [publishing action](https://github.com/pypa/gh-action-pypi-publish) generates
attestations using the same OIDC identity. Only its top-level publish jobs have
`id-token: write`; reusable CI has no publishing authority.

## Prepare a candidate

- Confirm the release scope, supported environments, and all outstanding
  acceptance evidence in [#5](https://github.com/ned2/dashpot/issues/5).
- Keep `pyproject.toml`'s version, `BUNDLED_SKILL_VERSION` in
  [registry.py](../src/dashpot/sessions/integrate/registry.py), and the two version occurrences in
  [the bundled skill](../src/dashpot/skills/dashpot-issue-work/SKILL.md) aligned.
  Relock after a version or dependency change as
  [AGENTS.md](../AGENTS.md#code-conventions) describes.
- Write the matching `## X.Y.Z` changelog entry and update support evidence.
  Before tagging, update the changelog, the installation guide and the README so
  that they no longer say the release is unpublished, and set the intended
  publication date.
- Land the reviewed preparation on `main` through the repository's normal
  workflow. Do not close #5 just because preparation has landed.

Run locally in the assigned checkout:

```bash
uv sync --locked --group dev
uv run pre-commit run --all-files
uv run pytest -q
uv build --no-sources
uv run python scripts/check_distributions.py dist
uvx --from twine==7.0.0 twine check --strict dist/*
uv run python scripts/smoke_install.py dist/*.whl dist/*.tar.gz
```

The archive check expects exactly one wheel and one source distribution for
the declared version. Use a fresh output directory if `dist` contains other
versions. Twine is a separately pinned release tool, not an application or
development dependency. [README-pypi.md](../README-pypi.md) is the compact PyPI
description; its links are absolute so they work on the package index. Preview
that page after TestPyPI publication as well as checking metadata locally.

A release run of CI, for a tag or a manual candidate, runs the source suite on
both endpoint Python versions, 3.13 and 3.14, for Ubuntu/macOS, and on Debian 12’s
maintained Git 2.39.x package. A pull request's CI leaves macOS out
([ADR 0189](adr/0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)),
so the candidate's run may be the first to test some merged changes there. To
find a macOS defect before preparing the candidate, dispatch CI on `main`:

```bash
gh workflow run ci.yml --ref main
```

The build job creates
the source distribution and its wheel with `uv build --no-sources`, checks
metadata, and uploads one `distributions` artifact containing:

- `dist/`: the two package files;
- `SHA256SUMS`: hashes of those files;
- `release-notes.md`: the selected changelog entry;
- `build.json`: source commit/ref, workflow run, Python/platform, and uv version.

Installed-artifact jobs download those files, verify the hashes, and install
each independently. They run outside the source checkout with fresh runtime
dependency resolution, exercise a Local Issue Markdown Project without gh,
open the TUI at two sizes, and execute all three hook publishers from an
environment whose path contains spaces. Unrelated harness settings survive
install/remove. These tests do not replace real-host acceptance.

## Host acceptance

Record the candidate commit and artifact hashes with every result, plus OS
version, architecture, Python, Git, gh, terminal, Codex, Claude Code and OpenCode
versions. Final publication requires passing evidence for every claimed
combination. For 0.1.0 that is Linux x86-64 with each supported harness. Record
that evidence in [#5](https://github.com/ned2/dashpot/issues/5).

- [ ] Install the candidate through `uv tool install /absolute/path/to/wheel`;
  verify `dashpot --version` and `--help` outside the Dashpot source checkout.
- [ ] Collect a real GitHub-backed Project headlessly and interactively. Confirm
  Issue, Pull Request, and Repository freshness and inspect Diagnostics.
- [ ] Collect Local Issue Markdown without gh. Exercise missing Git and missing
  or unauthenticated gh; verify the actionable failure rather than empty data.
- [ ] Verify main/linked Worktree configuration discovery and ignored state
  cleanliness. Exercise Branch integration with Debian 12’s maintained Git 2.39.x package
  or the validated CI leg.
- [ ] Open compact and wide terminals; navigate Issues, Pull Requests, `?`, Legend,
  and configuration controls, then quit cleanly.
- [ ] For each supported harness, install and diagnose integration, verify hook
  trust and the live process adapter, and start/switch/stop Issue work from an
  already-running Agent Session.
- [ ] Verify running/waiting lifecycle, OpenCode's asking state, normal exit,
  killed-session recovery, linked Worktree routing, and the documented
  relocation/resume procedure.
- [ ] Reinstall a candidate in another temporary tool location and rerun
  integration; confirm repaired publisher paths and matching managed skills.
  Remove integration and verify unrelated hooks remain.

Validate each harness at the last verified release that the README's
[Supported harnesses](../README.md#supported-harnesses) table names. If the host
has moved on to a newer release, that one is not the last verified release until
its [acceptance run](../README.md#harness-acceptance-runs) passes. Failures in a
claimed contract block publication until fixed or the supported surface is
explicitly narrowed and the docs/metadata updated. A newly filed follow-up
Issue does not by itself waive acceptance.

### macOS acceptance

These checks do not hold up 0.1.0. The later release that adds macOS on Apple
Silicon ([#911](https://github.com/ned2/dashpot/issues/911)) must pass them on a
real host before it claims support. CI's macOS jobs do not replace them. On an
Apple Silicon host, complete the whole checklist above, and:

- [ ] Install the locked development environment with
  `uv sync --locked --group dev`, then run the complete test suite and the
  package build.
- [ ] Collect a real Git Repository from its main checkout and from a linked
  Worktree, and confirm that every Worktree is listed.
- [ ] Verify BSD `ps -o` process identity against a live Codex Agent Session.
- [ ] Capture each failure that only macOS has in an Issue, then fix it or
  narrow what the release claims.

Record the evidence in #911, not in #5. The change that then claims macOS
restores the `Operating System :: MacOS` classifier in `pyproject.toml`, updates
the support text in the README, `README-pypi.md`, the changelog and the
[installation guide](installation.md#supported-environments), and amends ADR 0240
with a new ADR.

## Rehearse

After this workflow is on the default Branch, run a verification-only rehearsal:

```bash
gh workflow run release.yml --ref main -f candidate-tag=v0.1.0
```

Manual dispatch verifies the selected revision belongs to `main` and matches
the candidate version. It runs the same CI workflow as a tag release, including
the macOS jobs. It never
publishes to production. After separate authorization, request TestPyPI upload:

```bash
gh workflow run release.yml --ref main -f candidate-tag=v0.1.0 -F publish-testpypi=true
```

Review the `testpypi` environment approval, watch the run, and inspect the
attestations and rendered package page. Download the exact wheel from that
TestPyPI release and compare its SHA-256 with the workflow artifact before
installing it in a fresh environment with dependencies from production PyPI.
The same smoke script accepts a downloaded local wheel. TestPyPI has a separate,
incomplete dependency inventory; do not make both indexes candidates for every
dependency. See [TestPyPI guidance](https://packaging.python.org/en/latest/guides/using-testpypi/).
Record the successful download/install evidence in #5. Changed candidate bytes
cannot overwrite a TestPyPI filename; use a new explicitly scoped candidate
version when another upload is necessary.

## Publish

After the host checklist and rehearsal pass, obtain explicit publication
authorization. From the verified `main` commit, the operator creates and pushes
one tag:

```bash
git tag -a v0.1.0 -m 'Dashpot 0.1.0'
git push origin refs/tags/v0.1.0
```

The workflow validates the tag/version and main ancestry, runs all required CI
jobs, then waits for `pypi` environment approval. Check the exact commit and
acceptance evidence before approving. The publisher downloads and verifies the
same artifact that passed installation tests; it does not rebuild. In-flight
release runs are not cancelled by later pushes. After PyPI succeeds, a separate
job creates the GitHub Release using the same archives, checksums, build context,
and release notes. The GitHub Release is informational, not another trigger.

Verify `uv tool install --python 3.14 dashpot` from production PyPI in a fresh
tool environment. Confirm the version, help, headless and interactive collection,
both public files, their hashes, and their provenance links. Record the public
installation evidence and close #5 only then.

## Recover an interrupted release

Download and preserve the original workflow's `distributions` artifact before
its 30-day retention expires. Run `sha256sum -c SHA256SUMS` from its root (`shasum
-a 256 -c SHA256SUMS` on macOS). Inspect the failing job and compare index file
hashes with these exact files before doing anything else.

- **Nothing uploaded:** fix account/configuration failures and rerun failed
  jobs using the original verified artifacts. Source changes require a new
  candidate and all gates again.
- **Only some files uploaded:** compare every existing index filename and hash
  with the originals. A mismatch stops recovery; publish corrected code as a
  new version. For matching partial uploads, the operator can approve a narrowly
  reviewed recovery workflow using the same `release.yml` publisher identity:
  download the original run's artifacts, verify hashes, put only missing files
  in the upload directory, and use the same attesting publish action. Keep
  environment approval and OIDC permissions. Do not blindly rerun a full upload
  or enable `skip-existing` to hide mismatched bytes.
- **PyPI succeeded, GitHub Release failed:** verify both PyPI hashes, then rerun
  only the GitHub Release job. If a Release was already created, inspect it and
  attach only missing assets from the original artifact; do not publish again.
- **A released version is defective:** document the problem, consider yanking
  that version on PyPI, and prepare a new version. Do not move an existing tag
  or delete files expecting to reuse their names.

[PyPI filenames cannot be reused](https://pypi.org/help/#file-name-reuse), even
after deletion. Recovery must preserve the relationship between tested bytes,
published bytes, and provenance.

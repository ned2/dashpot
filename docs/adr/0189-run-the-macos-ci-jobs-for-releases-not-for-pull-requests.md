---
status: amended
date: 2026-12-28
amended-by: 0240-support-only-linux-in-the-first-release.md
---

# Run the macOS CI jobs for releases, not for pull requests

Amended by [ADR 0240](0240-support-only-linux-in-the-first-release.md): the
first release supports Linux only. Apple Silicon is a target of a later release,
and its host acceptance is tracked in
[#911](https://github.com/ned2/dashpot/issues/911), not in #5. The decision on CI
below stands.

Every full-lane pull request started four macOS jobs, `test` and `install` on
both Python versions, and `CI required` needed all four. When GitHub has no
macOS runner to give, a job is cancelled after about 15 minutes with "The job
was not acquired by Runner of type hosted even after multiple attempts", and a
pull request with nothing wrong is blocked. From 2026-12-26 to 28 that
happened in 27 of 36 runs
([#782](https://github.com/ned2/dashpot/issues/782)).

The 622 CI runs from 2026-08-28 to 2026-12-28 show what the jobs found. The
macOS tests failed while Linux passed in 32 runs, and logs survive for 13:

| Cause | Runs |
| --- | --- |
| A Dashpot bug that only macOS has: `killpg` answers EPERM for a group of zombies ([#576](https://github.com/ned2/dashpot/pull/576)) | 1 |
| A Dashpot race on any host that only the macOS runners hit ([#633](https://github.com/ned2/dashpot/issues/633), [#722](https://github.com/ned2/dashpot/issues/722), where the cause is inferred) | 6 |
| A test that was not portable | 2 |
| A timing-sensitive test | 4 |

The macOS `install` jobs finished 865 times and never failed unless a Linux
`install` job failed in the same run. So macOS verification finds real
defects, but rarely.

## Decision

**A pull request starts no macOS job.** Its `test` and `install` jobs run on
Ubuntu only, on both Python versions.

**Every other run of `ci.yml` keeps all four macOS jobs, and `CI required`
needs them.** Those are the Release workflow's call, for a tag or a manual
candidate, and a manual dispatch.

The two matrices choose their platforms from `github.event_name`. A called
workflow has its caller's `github` context
([GitHub's documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations)),
so the Release workflow's call arrives as a `push` or a `workflow_dispatch`.
`CI required` judges the result of `test` and of `install` as a whole,
whatever platforms each ran on, so its rules are unchanged.

A change to code that behaves differently on macOS can still be checked before
it merges, by a manual run on its branch
([README](../../README.md#continuous-integration)). Whoever makes the
change judges whether to; no gate requires it.

macOS support does not change. Apple Silicon stays a release target under
[ADR 0034](0034-publish-an-alpha-with-patch-compatible-interfaces.md), and its
host acceptance stays with [#5](https://github.com/ned2/dashpot/issues/5).

## Considered options

- **Keep the macOS jobs on pull requests without requiring them.** Rejected: a
  job that never blocks still leaves a red or pending result to explain on
  each pull request.
- **Keep one of the four macOS jobs on pull requests.** Rejected: one job
  still needs a runner, so a shortage still blocks.

## Consequences

A macOS-only defect can reach `main` and surface at the next manual or release
run, some merges after the change that caused it. Whoever prepares the release
then has to find that change. A race that only the macOS runners hit goes
unseen for as long.

A release still waits for a macOS runner, and a shortage then delays it.

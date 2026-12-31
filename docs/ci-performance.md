---
status: living
date: 2026-12-31
---

# CI and test performance

CI runs the full suite on both supported Python versions: on Ubuntu for a pull
request, and on Ubuntu and macOS for a release or a manual dispatch
([ADR 0189](adr/0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)).
It reduces waiting through documentation-only verification and process-parallel
tests. The same
parallel execution is the local default for pytest and the development gates.

## Documentation lane

[`ci_lane.py`](../scripts/ci_lane.py) classifies the complete PR diff, including
both paths of renames. Only Markdown at the root or under `docs/` and
`conformance/` qualifies, except the root Markdown the build reads
(`README-pypi.md` and `CHANGELOG.md`, whose checks run in the build job).
Other files, mixed changes, empty diffs, and an unavailable comparison select
full verification. Manual and reusable workflow invocations always select full
verification. The lane decides which jobs run; the kind of run decides whether
`test` and `install` cover macOS.

Quality checks, PR ancestry validation, and the revision artifact run in both
lanes. The aggregate gate accepts the expensive jobs' skipped results only after
successful documentation classification. Every failure, cancellation, missing
result, or unexpected skip fails the gate. The required check name and
integration artifact contract stay unchanged.

Pre-integration tests run both commands against real documentation-only and
mixed Git diffs, pass the emitted `GITHUB_OUTPUT` lane into the aggregate, and
check accepted and rejected skips. Workflow inspection confirms quality and
revision-artifact publication remain unconditional for PRs. A live docs-only PR
can confirm GitHub's orchestration after this workflow lands on `main`; this
implementation PR necessarily selects the full lane.

## Local parallel tests

Use the checkout's locked development environment:

```bash
uv sync --locked --group dev
uv run pytest -q
```

Each worker has its own Python process and runs its assigned tests sequentially.
The default uses half the available CPU count, rounded down and bounded to one
through eight workers. The count is `os.process_cpu_count()`, which respects
CPU affinity where the platform reports it. This leaves CPU headroom and
selects eight on the measured 32-thread machine. `-n N` overrides automatic selection; `-n 0` runs serially
for debugging and reproduction. Explicit `-n logical` retains xdist's meaning.
Four workers failed a layout-readiness assertion on measured hosted runners,
so CI explicitly uses two. Automatic selection is a conservative starting
point, not a reliability guarantee for every machine or background workload.

For the full local review gate, use the evidence helper rather than a separate
uninstrumented full-suite run:

```bash
review_base=$(git rev-parse origin/main)
uv run pre-commit run --all-files
uv run --locked python scripts/review_coverage.py --base "$review_base"
uv run --locked python scripts/review_coverage.py --base "$review_base" --check
```

The helper combines worker coverage and records the command in the same source
and report evidence as serial execution. Omit `--workers` to inherit the same
automatic policy; `--workers N` overrides it and `--workers 0` is explicitly
serial even with parallel pytest defaults. The source digest binds evidence to
the pytest configuration and worker-selection hook as well as application code.
Worker crashes fail without automatic restarts. Keep one coverage run and one
writer per Worktree, as required by the [local review gate](../README.md#local-review-gate).
Worker coverage does not implicitly add application-spawned subprocess coverage.

## Settings that save time

Four settings change how the tests run, never which run or what they check.
When a test fails only in a full run, turn them off one at a time:

| Setting | What it does | To turn it off |
| --- | --- | --- |
| `--dist=worksteal` | A worker that runs out of tests takes some from another | Pass `--dist=load`, or run serially with `-n 0` |
| Rarer garbage collection | Leaves what loading the tests built out of garbage collection, and collects after 10,000 new objects rather than Python's 2,000 | Pass `--python-gc` |
| CSS parsed once | Each worker parses a stylesheet once, then gives each Textual app its own copy of the rules | Pass `--parse-css-per-app` |
| No Git maintenance | Git never packs a test repository after a command | Remove `[maintenance]` and `[gc]` from `suite_git_config` in `tests/conftest.py` |

```bash
uv run pytest -q -n 0 --python-gc --parse-css-per-app tests/test_app.py
```

What to know when a test fails:

- **An unclosed resource or an unawaited coroutine** may be reported against a
  later test than the one that left it, since garbage collection finds it, and
  often against the worker's last test, as each worker collects once more when
  that ends. Read the file or coroutine the warning names, see which tests that
  worker ran before with `-v`, and run each suspect alone with `-n 0`: the last
  collection then blames the right one. Under xdist, what only pytest finds
  after that last collection still does not fail the run, such as a cycle that
  a fixture gave the worker's last test; it does with `-n 0`.
- **Tests that share a worker** differ from run to run. A test that fails
  because of what another left behind is the one to fix, not the order.
- **CSS** is keyed by its text, where it came from, its precedence and the
  theme's variables, which is everything Textual's parser is given. An app gets
  a copy, so a change it makes reaches no other app. Invalid CSS is parsed every
  time. `tests/test_parsed_css.py` checks each of these, and fails if a Textual
  upgrade stops using the replaced function. The `dashpot` command that
  `tests/test_real_terminal.py` starts is its own process and parses for itself.

### What they save

Together they take about 22% off a full run at `-n 8`: 175 seconds on average
against 224. One run before and one after were taken in turn, three times, then
two more after, once an unrecorded run in each checkout had warmed its caches.
The machine was a laptop with 16 logical CPUs (AMD Ryzen 7 7730U, 15 GiB RAM,
Linux, Python 3.15.2), also in ordinary use. "Before" is `6401266f`.

| | Before | After |
| --- | --- | --- |
| Time (seconds) | 217, 228, 227 | 177, 172, 176, 178, 172 |
| Load average as the run began | 7.7, 5.6, 5.7 | 3.9, 3.1, 3.5, 6.5, 5.3 |
| CPU time of all eight workers (seconds) | 810, 802, 797 | 707, 705, 708, 715, 700 |
| First worker to finish, before the last (seconds) | 71, 70, 71 | 2, 3, 2, 1, 3 |
| Peak memory of a worker | 200–243 MB | 231–338 MB |
| Peak memory of all eight, added up | 1.8 GB | 2.1–2.2 GB |

Every run passed: the same tests, and sixteen new ones after. Most of the time
saved is work stealing's. Before, a worker sat idle for about 45 seconds on
average while the last one finished, and after for 1 or 2. The garbage
collection and CSS settings took 12% off the CPU time, which leaves out the
processes that tests start.

The garbage collection and CSS settings were measured alone on 30 tests of the
dashboard, run serially three times each:

| | CPU time (seconds): median, range | Peak memory |
| --- | --- | --- |
| Neither | 21.7, 21.3–21.9 | 124–125 MB |
| CSS parsed once | 19.6, 19.6–20.1 | 126 MB |
| Garbage collected after 50,000 | 19.9, 19.3–25.9 | 159–160 MB |
| Both, at 10,000 | 17.2, 17.1–17.5 | 159–162 MB |
| Both, at 25,000 | 17.3, 17.2–17.4 | 171–174 MB |
| Both, at 50,000 | 18.6, 17.7–23.4 | 158–160 MB |
| Both, at 100,000 | 17.8, 17.4–25.9 | 163–164 MB |
| Both, at 200,000 | 18.6, 18.4–21.2 | 171–172 MB |

No threshold above 10,000 saved more time reliably. An earlier set of the same
runs favoured 50,000 by about 5%, and this one favours 10,000, which also
reports sooner what a test left open. Neither Git maintenance nor a threshold of
10,000 without the CSS setting has a figure here: the first was not measured
alone, and the runs of the second varied too much to use.

In CI, with its two workers, the test steps took this long in the six runs
before and in the first two with these settings
([first](https://github.com/ned2/dashpot/actions/runs/52935840590),
[second](https://github.com/ned2/dashpot/actions/runs/52938546493)):

| Test step (seconds) | Before | After |
| --- | --- | --- |
| Python 3.13 | 441–594 | 421, 425 |
| Python 3.14, with coverage | 465–586 | 572, 431 |
| Debian, Git 2.39 | 388–577 | 392, 351 |

CI's runners vary too much for two runs to give a percentage. Its Python 3.14 is
3.14.4, which collects garbage in many small steps; later releases, such as
3.14.8, collect as 3.15 does. On 3.14.4 the same 30 tests took a median of 17.3
seconds of CPU time with neither setting (16.9–18.6), 16.9 with the garbage
collection one alone (16.8–22.1), and 14.9 with both (14.6–19.6). So the garbage
collection setting made no clear difference there, and took about 75 MB more a
worker.

## Repeatable measurements

The benchmark helper runs the full suite with zero, two, and four workers,
interleaved across three repetitions. It records elapsed process time, platform,
Python version, CPU count, Git revision, exact commands, JUnit results, and logs.
It rejects failures and changed test identities/outcomes across configurations.

```bash
uv run python scripts/benchmark_tests.py --output .review-coverage/benchmark
uv run python scripts/benchmark_tests.py --output .review-coverage/benchmark-cov --coverage
```

Use a fixed, clean revision and avoid concurrent test runs when comparing timings.
`--workers` and `--repeats` allow focused follow-up measurements. Compare coverage
executed/missing lines as well as counts; timing-dependent paths can vary, so
unexplained differences require investigation.

Manual CI dispatch, which includes the macOS jobs, accepts `test-workers` for
ordinary full-matrix comparisons.
Its optional `benchmark` input compares serial execution with `test-workers`
(two by default), three times each, on macOS's minimum
Python, Ubuntu/Python 3.14 with coverage, and Debian minimum-Git. Remaining jobs
retain full verification. Benchmark logs, JUnit reports, and coverage reports are
uploaded as artifacts, including on failure. Python 3.14 coverage diagnostics
include process IDs so worker SysMonitor evidence remains attributable.

The local helper defaults to evaluating all three counts. Hosted benchmarking
uses the selected count so an unsuitable candidate need not interrupt repeated
validation of the chosen configuration. Selecting zero measures serial only.

Measure whole-job and aggregate-gate time too: setup, runner scheduling, and the
slowest required job determine how long a person waits. The target for this
change is a 25% reduction in median full-gate time, with unchanged verification
and no new intermittent failures. It is an evaluation target, not a guarantee.

## Measured results

At revision `f75abdc344497ee9afc5c6598a93e4cb3bdd3ead`, local Python 3.14.7 coverage
runs on an Intel Core i9-13900K (32 logical CPUs, Linux) produced:

| Workers | Three full-suite times (seconds) | Median | Reduction from serial |
| --- | --- | --- | --- |
| 0 | 201.02, 203.30, 206.67 | 203.30 | — |
| 2 | 116.40, 114.98, 116.72 | 116.40 | 42.7% |
| 4 | 80.63, 83.03, 80.89 | 80.89 | 60.2% |

Each run passed 1,532 tests and 159 subtests. These are elapsed process times,
including coverage, rather than pytest's slightly shorter internal duration.

The [hosted candidate comparison](https://github.com/ned2/dashpot/actions/runs/35120362971)
rejected four workers on Debian and macOS: Debian's serial and two-worker runs
passed in 330.42 and 213.13 seconds; four workers failed the refresh indicator's
layout-readiness assertion. macOS passed its first four-worker run, then failed
the same assertion on the second. Explicitly holding the fake source until
release, for at most two seconds, was meant to remove a separate lifetime race,
but did not resolve this four-worker rendering failure. The test kept its
assertions and 1.5-second readiness deadline.

Two workers are the CI candidate: local four-worker success does not establish
hosted reliability.

[#341](https://github.com/ned2/dashpot/issues/341) later found two local causes
of the same assertion failing under contention, with 16 workers on two cores.
The test read the alert's region one frame after it was shown. The fake
source's hold also still expired after two seconds, and a single
`pilot.pause()` took 1.7 seconds there, so the held refresh landed and hid the
alert while the test was still reading it. The test now settles the alert's
geometry, gated fakes hold for `RELEASE_TIMEOUT` (10 seconds) in
`tests/app_harness.py`, and `wait_until` defaults to 5 seconds. Whether these
were also the hosted four-worker failure is untested: that comparison has not
been repeated.

The completed Ubuntu 3.14 coverage repetitions in that run had serial times of
261.35, 236.29, and 248.87 seconds (median 248.87), versus 160.57, 154.34, and
141.27 seconds with two workers (median 154.34, 38.0% faster). All six passed.
The unfinished final four-worker repetition was cancelled after the other
platforms rejected that count; it is not counted as a successful run.

All local serial and two-worker runs covered the same 10,193 of 10,607
production statements, with identical executed lines. Ubuntu's coverage varied
between 10,192 and 10,194 statements in both serial and parallel runs. The
executed-line unions across three repetitions were identical: variation was
limited to the existing unmatched-Agent-Session returns in `agents.py` and
alternative concurrent-Worktree-creation diagnostics in `worktrees.py`.
No production source changed. Worker debug logs identify SysMonitor cores by
process ID; the controller's initial `-none-` entry is not the worker core.

The [ordinary serial full-matrix run](https://github.com/ned2/dashpot/actions/runs/35120780797)
passed all jobs at the same test-source revision. Gate execution took 372 seconds,
measured from the first job start to completion of `CI required`, excluding the
deliberate benchmark queue. Whole test-job times ranged from 259 to 353 seconds;
Debian took 346 seconds including setup. These single-run timings provide context
for the repeated suite measurements, not a controlled median gate comparison.

The [selected-configuration benchmark](https://github.com/ned2/dashpot/actions/runs/35123084668)
at `94093cafc6119dafb9130ac36d523b5db14d928f` passed all 18 representative
full-suite runs, with identical JUnit test identities and outcomes. Its test
sources match the earlier revision; only benchmark controls and documentation
changed. Hosted runner medians confirm the two-worker choice:

| Environment | Serial runs (seconds) | Two-worker runs (seconds) | Median reduction |
| --- | --- | --- | --- |
| Ubuntu, Python 3.14 coverage, 4 CPUs | 305.69, 293.53, 307.77 | 189.12, 189.33, 194.34 | 38.1% (305.69 → 189.33) |
| Debian 12, Python 3.11, Git 2.39, 4 CPUs | 335.47, 301.03, 310.73 | 194.29, 187.61, 202.04 | 37.5% (310.73 → 194.29) |
| macOS ARM64, Python 3.11, 3 CPUs | 400.89, 309.57, 286.71 | 204.86, 177.61, 164.46 | 42.6% (309.57 → 177.61) |

Each run passed 1,532 tests and 159 subtests without retries or worker restarts.
Ubuntu's production coverage again varied only at the existing paths described
above. This batch's parallel union omitted `worktrees.py:563`, the alternative
diagnostic when a competing Worktree creator has already finished; it executed
the initializing-creator diagnostic instead. The earlier two-worker batch covered
both paths. The concurrent-creation test still asserts one successful creation,
one refusal, and preservation of the winning Worktree and Branch. No unexplained
coverage loss was observed. The other supported CI legs also passed with two
workers in this run.

The [ordinary two-worker full-matrix run](https://github.com/ned2/dashpot/actions/runs/35123764103)
passed with a 261-second gate, versus the serial run's 372 seconds: 29.8% less
execution time in this pair. Whole test jobs took 126–238 seconds, with Debian
at 187 seconds. This meets the 25% target for this pair; it is not evidence of a
controlled 25% median gate reduction. Final PR validation records subsequent
ordinary gate runs separately from the deliberately longer benchmark workflow.

## Higher local worker counts

A follow-up at `9762cdc61198b64698d24be39f8eeb5cc3f85b5a` evaluated higher counts
on the same i9-13900K machine with 32 logical CPUs and 64 GiB RAM. All timings
include coverage. The initial four-worker run passed in 106.26 seconds and
eight passed in 65.87 seconds; sixteen failed the existing refresh-indicator
layout assertion after 50.58 seconds. Faster failure is not a usable speedup.

Three further eight-worker runs passed in 65.11, 65.69, and 66.50 seconds,
median 65.69. Each preserved the same 1,533 JUnit test cases and 159 subtests.
Across these repetitions, eight workers executed every production line seen in
the four-worker comparison; individual runs varied at existing timing-dependent
paths. No test assertion or readiness deadline changed for this experiment.

Eight is the highest repeatedly validated count here, not a universal safe
maximum. Counts nine through fifteen and above sixteen have not been validated.
The automatic policy caps at eight and reserves half the available CPUs;
explicit larger counts remain available for controlled experiments. Hosted CI
keeps its independently validated two-worker setting. Reduce the local count
when concurrent workloads consume CPU or memory.

## UI profiling

Profile representative dashboard navigation and tooltip tests separately from
unprofiled timing runs:

```bash
uv run python -m cProfile -o /tmp/dashpot-ui.prof -m pytest -q -n 0 tests/test_dashboard_interaction.py tests/test_header_tooltips.py
uv run python -m pstats /tmp/dashpot-ui.prof
```

The initial 26-test sample took 37.42 seconds unprofiled and 75.99 seconds under
cProfile on the development machine. Stylesheet application accounted for 32.10
cumulative seconds in the profile; event-loop polling accounted for 12.29 seconds
of self time. Cumulative async timings overlap and profiler overhead can change
Textual's CPU-idle detection, so these are diagnostic signals rather than
additive wall-time components.

The harness retains fresh application instances, production CSS, real Pilot
interactions, and condition-based readiness checks. Textual's `Pilot.pause()`
waits for message processing and idle state; removing it indiscriminately would
weaken synchronization. Tooltip tests already shorten the production tooltip
delay to 10 ms. Lowering timeout ceilings would not accelerate successful
condition-based waits. Sharing mutable applications across tests is not
justified by this profile. Nor, it seemed, was replacing stylesheet processing;
for [#976](https://github.com/ned2/dashpot/issues/976) that was measured again,
and the suite now
[parses each stylesheet once](#settings-that-save-time) per worker. Applying the
rules to widgets is still Textual's own work in every app.

The dashboard harness disables optional animations through Textual's public
`animation_level` setting. These tests assert settled state and layout, rather
than intermediate animation frames; a test of motion can explicitly restore
`app.animation_level = "full"`. Three unprofiled runs of the 26-test sample had
baseline times of 37.42, 35.28, and 36.55 seconds (median 36.55); the harness
change yielded 34.67, 35.39, and 35.00 seconds (median 35.00, about 4% faster).
This modest gain is independent of parallel execution and does not justify
removing readiness or rendering synchronization.
The isolated 4% figure applies only to this representative sample. No isolated
whole-suite percentage is attributed to the harness change; the full-suite
measurements above validate the combined changes.

# AGENTS.md

Guidance for AI coding agents working in this repository.

## Orientation

Dashpot is a passive terminal view of declared Issues, repository state, and
active coding-agent runs. Observation never mutates; the named management
commands (`init`, `integrate`, `work start` / `work relocate` / `work stop` /
`work forget-subagents` / `work assign` / `work unassign`, `branch delete`,
`worktree create`, `worktree remove`, `events remove`, `trust add`, `trust remove`)
and the dashboard's
mutating keys (`f`, a Remote Fetch;
`x`, a Cleanup; `X`, a Cleanup of a Project's Finished Worktrees) mutate only
what they name, on explicit invocation, and a
Cleanup — deleting a Branch or removing a Worktree — only what a person
selected from a preview and confirmed
([ADR 0008](docs/adr/0008-let-management-commands-mutate-on-explicit-invocation.md),
[ADR 0014](docs/adr/0014-fetch-remotes-on-explicit-key-press.md),
[ADR 0019](docs/adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md),
[ADR 0214](docs/adr/0214-remove-finished-worktrees-together-after-one-confirmation.md);
`events remove` removes only the Event Log files dated before the day it is
given, [ADR 0059](docs/adr/0059-keep-an-append-only-event-log-in-each-checkout.md)).
The shared context for humans and agents is the README:

- [Development setup](README.md#development-setup),
  [Quality gates](README.md#quality-gates), and
  [Continuous integration](README.md#continuous-integration)
- [Contributing](README.md#contributing) — the branch, push, and CI workflow
- [Domain language](docs/domain-language.md)
- [Project configuration](README.md#project-configuration)
- [Agent sessions](docs/agent-sessions.md) — how sessions are observed and
  [Issue work opt-in](docs/agent-sessions.md#issue-work-opt-in)
- [Design](docs/design.md) and the [Documentation map](README.md#documentation-map)
- [Module index](docs/module-index.md) — the module that owns each domain concept,
  kept complete by `scripts/maintain_docs.py`

The Worktrees pane also supports explicit terminal/clipboard actions: `Enter`
opens the selected Worktree and `y` copies its path. These actions do not
establish Issue work or relocate an Agent Session
([launcher contract](docs/installation.md#open-worktrees-and-copy-paths)).
In the Sessions pane, `Enter` shows the tmux pane running the selected
session and sends it no input
([what it needs](docs/installation.md#show-a-sessions-tmux-pane)).
In either pane, `d` opens a review of the row's Worktree since it left the
Integration Branch, fetching nothing and writing no state
([review contract](docs/installation.md#review-a-worktrees-changes)),
and `m` shows the same changes as functions in the Code Map, the third Peer
Screen. `3` opens it on the checkout the dashboard was started in, until `m`
has mapped another. The Code Map only reads, and runs a Project's own programs
only once a person has trusted its Repository
([guide](docs/installation.md#explore-a-checkouts-code)).

## Issue work lifecycle

Use the model-invoked `dashpot-issue-work` skill whenever work belongs to an
Issue. It owns the resolve, opt-in, Worktree dispatch, handoff, recovery, and
finish sequence while this file supplies this Repository's commands and gates.
`dashpot integrate <harness>` installs or updates the skill beside the
lifecycle hooks; if the skill is unavailable, ask the user to run
`dashpot integrate codex`, `dashpot integrate claude-code`, or
`dashpot integrate opencode` from the observing tool install
([leading parallel Issue work](#leading-parallel-issue-work)).

For this Repository, invoke Dashpot through `uv run dashpot` in the Worktree
where work happens. Hold the Issue Binding through the whole engagement,
including every delegated task, final push, and CI run. A plain tool-call
`cd`, or a sub-agent's shell elsewhere, does not relocate an Agent Session.
Codex relocation uses sequential `codex resume <session-id> -C <path>`, and
the old client must exit to release the thread before the resumed client can
continue it; an active run declares its target with `work relocate`
before exit, and the resumed turn verifies the preserved run with `work show`
before using `work start`. Claude Code uses `EnterWorktree`, which carries an
active run along, so it too checks `work show` before using `work start`.
A root OpenCode session moves itself with OpenCode's own session move, and
only on the user's shared OpenCode service; an active run moves with it, so
it too checks `work show` before using `work start`
([ADR 0094](docs/adr/0094-let-a-root-opencode-session-move-itself-for-issue-work.md),
[ADR 0108](docs/adr/0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md)).
Leave the Worktree in place unless the user explicitly requests Cleanup.

The lifecycle hooks `dashpot integrate <harness>` installs observe a session in
this checkout as live automatically. Observation is not Issue opt-in: the
`work start` / `stop` lifecycle above still applies. Run `dashpot integrate
<harness>` from the observing tool install; the main checkout also works, but
a pull into it then changes the code the hooks run. Never run it from an
Issue Worktree: the hooks bind the absolute path of the invoking
environment's publisher, and a linked Worktree's `.venv` is removed with the
Worktree, which would break every hook event on the machine. `integrate`
refuses such a binding and `--status` warns about one that already exists
([diagnosis](docs/installation.md#diagnose-an-installation)).

A sub-agent shares the session's Agent Run and needs no opt-in of its own. It
must leave `work start` / `stop` alone: running them from a sub-agent would
switch or end the whole session's Issue work, and a sub-agent's `work start`
in a Worktree other than the session's is refused as running where the
session is not
([ADR 0009](docs/adr/0009-hold-one-agent-run-per-session-across-worktrees.md)).
Dashpot refuses a Codex or OpenCode sub-agent's `stop` too, and its hook a
Claude Code one's, but that hook is best effort: it reads only the common ways
to write the command, and lets it run where it fails or is not installed
([ADR 0253](docs/adr/0253-refuse-a-claude-code-sub-agents-issue-work-commands-in-a-hook.md)).
So the rule still matters. The `start` / `stop`
calls belong to the main session only, as do `work assign` / `work unassign`,
with which a Lead attributes each sub-agent Worker to its own Issue
([ADR 0096](docs/adr/0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).

## Vocabulary

Before changing code, tests, or documentation, read the shared
[domain language](docs/domain-language.md). Use its terms consistently —
Agent Session versus Agent Run, Work Store, Issue Binding, Issue Hint, Worktree
versus Repository Anchor — in code, tests, messages, documentation, and commit
messages, and follow every _Avoid_ note. Update the domain language in the same
change that introduces or clarifies a shared term; record a qualifying design
decision as a new ADR in `docs/adr/`.

## Quality gates and integration

Before every commit, run the README's [local review gate](README.md#local-review-gate):
all-files pre-commit checks and the full suite with coverage, both clean.
Coverage replaces ordinary pytest for that gate. Its evidence still stands
when every path changed since the coverage run is `CHANGELOG.md` or is
documentation as CI's lane classifier defines it (`documentation_path` in
`scripts/ci_lane.py`): `review_coverage.py --check` accepts that delta and
names the paths it accepted, while the all-files pre-commit checks still
rerun. The classifier still counts `CHANGELOG.md` as a build input, so a
change that touches it is never documentation only: it needs a coverage run,
which later edits to `CHANGELOG.md` do not make stale. Skill text under
`src/`, the experiments and the traces are not documentation paths, since the
suite reads them, so a change to one reruns coverage. A change touching only
the Markdown that CI's [documentation lane](README.md#continuous-integration)
classifies skips the coverage run; confirm the classification with the
command the [local review gate](README.md#local-review-gate) gives rather
than by eye. Such a change still
runs the all-files pre-commit checks and gets independent review, and its PR's
validation section records that coverage was skipped because the change is
documentation only. Pre-push checks the pushed revision's lockfile, lint,
formatting, types, documentation, and distributions, and refuses a local path
in that revision or added by a commit being pushed that no remote has, and an
unsigned commit that no remote has; it skips pytest. These are Dashpot
development rules, not rules for Projects observed by the application.

### Independent review before integration

The agent implementing an Issue dispatches a review subagent using the
`code-review` skill before opening its integration PR. Supply the Issue and
acceptance criteria, a fixed base commit and the complete diff including new
files, applicable repository standards/domain language/ADRs, local validation
results, and verified coverage evidence from the local review gate unless the
change is documentation only. The skill
owns the review procedure and may delegate its Standards and Spec axes.
An unavailable skill is a reported blocker, not an implicit review exemption.

Review can start while checks run; its final decision waits for successful
validation and considers uncovered changed code, relevant failure paths, and
the tests' assertions. The gate measures `scripts/` beside the package, so a
change to a script shows its uncovered lines too
([local review gate](README.md#local-review-gate)). Line coverage measures
execution, not assertion quality or every branch outcome. Record review
results, finding dispositions, and source identity in the PR's validation
section. An exception to independent review requires explicit user direction
and a recorded reason.

Address findings, refresh validation for changed sources, and request focused
follow-up review of the fixes. Changed tests, conflict resolutions, or
CI-driven fixes can invalidate approval too. Verify the coverage source digest
after hooks and before push, except for a documentation-only change, which has
no evidence, and a [content-preserving rebase](#integration-and-rebase),
whose evidence stays that of the head it rebased; a commit that leaves the
digest unchanged does not invalidate review. Changes to the reviewed diff/base need appropriate follow-up review.
Green CI on unchanged reviewed code finishes verification without another
routine review. A PR's CI runs no macOS job;
[Continuous integration](README.md#continuous-integration) says how to run the
full set on a branch by hand, for a change that touches macOS-specific code.
Follow the README's [integration sequence](README.md#contributing)
and keep the Issue Binding through all delegated work and green PR CI.

### Integration and rebase

Pull requests integrate by squash merge on GitHub once the PR's own CI is
green ([ADR 0045](docs/adr/0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md)),
so the branch lands on `main` as one commit. Its body is the messages of the
branch's commits, not the PR body, so write each commit message to be kept. Its
title is the commit's subject when the branch has one commit, and the PR title
otherwise. The agent's work ends with the PR open, its validation section
recorded, and CI green; the operator reviews and merges. A PR does
not need to contain the current `main`, so `main` advancing past the branch's
base is not a reason to rebase. Nothing runs CI on `main` itself, so two PRs
that each passed on their own but conflict semantically surface on the first
run that contains both, which is the next PR branched from the new `main`;
the agent implementing that PR diagnoses the failure against `main` rather
than against its own change. When the branch conflicts with `main` textually,
this Repository authorizes the rebase: rebase the branch onto `origin/main`
and force-push the branch with an explicit lease on its previous head
(`--force-with-lease=refs/heads/<branch>:<old-head>`), without asking first.

A rebase is content-preserving when it applies without conflicts, or when its
only conflicts are in the generated indexes — the
[ADR index](docs/adr/README.md), and the frontmatter and table of each kind
index, the `README.md` of `docs/research/`, `docs/spikes/`, `docs/reviews/`
and `docs/proposals/` — and are resolved by running
`uv run python scripts/maintain_docs.py --write-indexes`. Two branches that
each add an ADR, or a document of one kind, always conflict there, and the
script resolves it mechanically. The hand-written
[measurements index](docs/spikes/measurements/README.md) counts beside them:
a conflict only in its table's rows and its `date:` line is resolved by
keeping both sides' rows unchanged and the later date. Two branches that each
add a trace conflict there too, since each appends its row at the table's end.
The evidence lists in the
[harness reference's Scope](docs/agent-harness-server-client-reference.md#scope-and-evidence)
count the same way: each measurement appends its own entry to its harness's
list, and a conflict only in those entries and that document's `date:` line
is resolved by keeping both sides' entries unchanged and the later date.
[`CHANGELOG.md`](CHANGELOG.md) counts the same way: a conflict only in its
entries is resolved by keeping both sides' entries unchanged, each as the side
that added, reworded or removed it left it. Where both sides changed the same
entry, no resolution keeps both, so the rebase is not content-preserving.
Confirm a content-preserving rebase with
`git range-diff --creation-factor=999 <old-base>..<old-head> <new-base>..<new-head>`.
It must pair every commit: one it shows only as `<` or `>` was not compared,
and at Git's default factor that can hide a dropped or rewritten entry. No
commit's added or removed lines may change outside those indexes' generated
parts and the measurements index's and the harness reference's `date:` lines.
Context lines may differ where `main` edited nearby; that is where the rows
and entries `main` added to the measurements table, an evidence list or the
changelog show, while the branch's own rows and entries stay unchanged.

A content-preserving rebase needs no further review: in place of the local
review gate, rerun only `uv run pre-commit run --all-files`, which checks the
regenerated indexes, and keep the coverage evidence of the head it rebased.
The PR's CI on the rebased head is the check for a semantic conflict with the
new base. Any other rebase resolves conflicts that change the reviewed diff:
rerun the local review gate against the new base and request focused follow-up
review. Record the old and new heads, the new base, and for a
content-preserving rebase the range-diff result, in the PR's validation
section.

### Running the gates under Codex

Under Codex on Linux, use the per-command sandbox-escalation mechanism for a
full gate only when its matching condition applies:

- `uv run pre-commit run --all-files`: the sandbox protects the tracked
  `.codex/config.toml`, while `end-of-file-fixer` opens every selected file for
  writing before deciding whether it needs a change.
- The local coverage command or `uv run pytest -q` on Python 3.14: when it runs under the
  restricted, network-disabled sandbox profile, its seccomp policy blocks the
  asyncio self-pipe wakeup
  ([openai/codex#15053](https://github.com/openai/codex/issues/15053)) and can
  make `asyncio.run()` wait five minutes while shutting down Textual's default
  executor. A network-enabled sandbox does not require escalation for this
  reason.

Scope each exception to the exact gate command and state its reason in the
escalation request. If per-command escalation is unavailable, ask the user to
run the gate. Keep the checkout's Python version unchanged and treat an
artificial timer or executor-shutdown patch as masking the environment fault
rather than fixing a test.

## Code conventions

The conventions the tooling enforces or the code assumes:

- Full type annotations on everything in `src/` (Ruff `ANN`), and ty clean
  with no blanket `type: ignore` — an ignore names its rule and says why.
- Check which screen is current through `current_screen` in
  `src/dashpot/ui/app.py`, or `current` in `tests/app_harness.py`, never on
  `app.screen` itself: ty takes such a check to be impossible, and silently
  skips the code after it or accepts any use of the screen there. The gate
  sees only skipped code, so review looks for the rest.
- Python 3.13 is the floor: a typing feature Python 3.13 provides
  (`TypeIs`, `deprecated`, a type parameter default) is imported from
  `typing` or `warnings`, never from `typing_extensions`, and Python
  3.14-only syntax is not written. A predicate is a `TypeIs` only when both
  answers are exact — a value that fails is never of the narrowed type — and
  stays a `TypeGuard` otherwise
  ([ADR 0105](docs/adr/0105-raise-the-python-floor-to-3-13.md)).
- Values at validating seams — untrusted input, persisted state, published
  wire shapes — are Pydantic models on the shared, frozen `PublishedModel`
  base in `src/dashpot/core/pydantic.py`
  ([ADR 0013](docs/adr/0013-adopt-pydantic-models-by-seam.md)). The seams
  below have their own base, which sets what an unknown field does
  ([ADR 0041](docs/adr/0041-distinguish-github-wire-models-from-configuration.md));
  another seam model subclasses `PublishedModel` and sets its own policy, as
  the Event Log's `EventModel` forbids unknown fields:

  | Base | Seam | Unknown fields |
  | --- | --- | --- |
  | `WireModel` | A selected GitHub response | Forbidden: the response's field contract is closed |
  | `ObservationModel` | A published observation or query value | Ignored unless the model sets a policy: query requests, contexts and continuations forbid them, keeping their closed key contracts |
  | `PersistedRecord` | A record Dashpot persists and a newer Dashpot may extend: a hook record, a Work Store record, a skill manifest | Kept (`extra="allow"`) |
  | `ConfigModel` | A configuration file whose key set is a closed contract | Forbidden, so a misspelt key is refused rather than ignored |

  Trusted internal values stay frozen, slotted dataclasses
  (`@dataclass(frozen=True, slots=True)`) and `Literal` unions. Identity is
  opaque and never derived from labels or paths.
- A boolean toggle in the dashboard shows its state by the presence of its
  `X`, never by its colour: build it from `MarkedSelectionList` or
  `MarkedCheckbox` in `src/dashpot/ui/marked_widgets.py`, not from Textual's
  stock `SelectionList` or `Checkbox`, whose `X` is always drawn and only
  recoloured, and give its button states one colour in `dashpot.tcss`.
- Textual runs a message handler (`on_ready`, `on_observation_finished`, …)
  on every class of the MRO that defines it, subclass first, so an override
  never calls `super()` — that would run the base handler twice. Keep the
  handler thin and delegate to a plain method, as
  `DashpotApp.on_observation_finished` delegates to `_accept_observation`, so
  work that must follow the handler has a method to override.
- Every module in `src/` and `scripts/` has a docstring, a package's empty
  `__init__.py` aside; test modules are exempt. No gate checks this rule,
  so review does. A docstring is written in the voice of the
  shared domain language and opens with one summary line: imperative for a
  function that acts (`"""Identify the supported Agent Session enclosing
  this command."""`), while a class, a property, or a function that only
  answers a question may instead name what it is or yields (`"""A
  management command refused before writing."""`, `"""Every record of
  ``git worktree list``, main working tree first."""`). A body may follow
  after a blank line when the summary cannot carry the contract alone.
  Comments explain why, not what.
- Tests drive public seams: `observe_agent_runs` with a fake process lookup
  rather than the process adapter, the `WorkStore` rather than its files,
  Textual screens through `App.run_test` / `pilot` and the waiting helpers
  in `tests/helpers.py`: `wait_until` for a change to begin, then `settled`
  for the geometry Textual lays out after it. A test of the shipped
  dashboard builds it with `dashboard_app` in `tests/app_harness.py`, whose
  `SnapshotQuerySource` serves the snapshot the collector observes, and
  waits on `first_load_landed` before reading a pane. A screen the
  dashboard opens is the current one before it has any widget, so a test
  that reads it gets it from `await_screen` there. `settle_screen`
  settles every region on a screen, and `footer_showing` waits on
  the Footer, which recomposes rather than settles. A fixture in
  `tests/conftest.py` makes every `run_test` start tasks eagerly, as the
  `dashpot` command does, so a test sets no task factory itself
  ([how `run_test` differs](docs/textual-implementation-notes.md#test-plan)).
  Fakes stand in for GitHub; nothing in the suite talks to the network.
- Every document under `docs/` declares `status` and `date` in frontmatter,
  every in-repo Markdown link resolves — path, heading anchor, and `#L`
  line fragment — and every ADR carries a four-digit number no other ADR
  claims, so a bare "ADR NNNN" in prose or in a code comment still names one
  document. The links checked are those in the tracked Markdown, outside
  code blocks, code spans and HTML comments, and those in the docstrings and
  comments of the Python under `src/` and `scripts/`, where a path is
  relative to the module.
  `scripts/maintain_docs.py` fails the gate on any of them. The
  [ADR index](docs/adr/README.md) is generated from the ADRs, and each kind
  index's frontmatter and table (`docs/research/`, `docs/spikes/`,
  `docs/reviews/`, `docs/proposals/`) from its documents' titles and
  frontmatter, below a hand-written introduction. So after adding or changing
  an ADR or such a document run
  `uv run python scripts/maintain_docs.py --write-indexes` and commit the
  result; the gate fails while a committed index is not what the script
  produces. When you move or rename a
  section, fix the pointers in the same change; when you finish work an ADR or
  a research note described as future, update that document's `status` rather
  than leaving a reader to discover it is stale. The vocabulary is in the
  README's [documentation map](README.md#documentation-map).
- No tracked text file or gzipped trace holds an absolute local path: one under
  a home directory (`/home/<name>/`, `/Users/<name>/`, or `-home-<name>-` as
  Claude Code names a directory after one) or in a Claude Code scratchpad
  (`/tmp/claude-<uid>/`). Write `$HOME`, `~`, `$ROOT` or `$SCRATCHPAD`, or
  where an example or a fixture needs a whole path, `/home/example/`.
  `scripts/check_local_paths.py` fails the gate on a home directory whose name
  is not in its short list of placeholders, and on every scratchpad path. It
  exempts by name the traces recorded before the rule, since documents record
  their hashes. That list is closed: have a new trace's runner redact it
  instead.
- Install with `uv sync --locked --group dev`.
- Within a task, relock with plain `uv lock` only to follow a `pyproject.toml`
  change the task makes: a dependency added, removed, or given a new version
  constraint, the Python floor (`requires-python`) moved, or the project
  version bumped. `uv lock` keeps every locked version still compatible, so
  each entry in the lockfile diff traces to that change. An upgrade
  (`--upgrade`, `--upgrade-package`, `--upgrade-group`) is its own task, as
  the README's [hook refresh](README.md#local-review-gate) is.

## Working in worktrees

Every checkout — the main worktree and each linked worktree — owns its own
`.venv`: run `uv sync --locked --group dev` inside the checkout you were
assigned before running anything there. Project state is per checkout too
(`.dashpot/state/` is ignored), which is why the Issue work lifecycle above is
run where the work happens.

There is no tracked `.envrc`. An `.envrc` you find in a checkout is local and
ignored, and may hold that user's credentials: never read, print, edit, copy,
allow or commit one. When `gh`, `issue show`, `work start` or a push fails
for credentials, stop and tell the user what failed, with a link to
[Credentials in a linked Worktree](docs/installation.md#credentials-in-a-linked-worktree).
Never switch to or borrow credentials you were not given: don't load the
environment of a checkout other than the one a command works in, export a
token yourself, point `GH_CONFIG_DIR` at another store, or run `gh auth login`
on the user's behalf. The one credential mechanism this Repository sanctions
is `direnv exec <the new session's own checkout>` when starting another Agent
Session, as [Starting another Agent Session](#starting-another-agent-session)
says.

### Starting another Agent Session

This applies when you start another Agent Session for the user's work, in a
terminal, a tmux window or pane, or detached, rather than a Sub-agent. A
harness experiment's fixture runs with isolated configuration and follows
[Leading parallel Issue work](#leading-parallel-issue-work) instead.

- Start it detached from your own process, in a tmux window or with
  `setsid -f`, so it neither descends from your Host Process nor ends with
  the command that started it.
- Its commands might not get your environment, and direnv may not have
  loaded an `.envrc` for them:
  [Starting a session from another session](docs/installation.md#starting-a-session-from-another-session)
  says when.
- Where an `.envrc` applies to the checkout the new session works in, start
  the session with `direnv exec <that checkout> <command>`. Never point it at
  another checkout. If no `.envrc` applies, which is usual in a linked
  Worktree, or you cannot tell, ask the user how the new session gets
  credentials. Don't work it out by inspecting your own environment.
- Write the brief to a file outside the checkout and have the session read
  it, rather than passing its text on the command line. `ps` shows a command
  line. Never put a token on a command line or in a brief.
- The brief has the session check its access first. For Issue work the check
  is its `work start`; otherwise it is `gh auth status --hostname github.com`,
  given no short timeout and never interrupted, since it may be renewing the
  stored login
  ([ADR 0221](docs/adr/0221-never-renew-a-gh-login-in-a-check-that-can-be-stopped.md)).
  Add `git ls-remote origin` if the session will push. On a failure the
  session stops and tells the user what failed; a failing `gh auth status`
  means `gh` is unusable, which an offline network causes too. Wait for this
  first report: a session that never started never reports.
- Name what each credential prohibition in a brief protects, such as one
  experiment's configuration directory, rather than forbidding credentials
  generally.

## Leading parallel Issue work

A Lead running the bundled `dashpot-execute-issues` skill fills each
Worker's brief from this file
([ADR 0092](docs/adr/0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md)).
In this Repository:

- A Lead merges only when the operator grants it merge authority for the
  arc; otherwise the operator merges, as
  [ADR 0089](docs/adr/0089-leave-the-pr-merge-to-the-operator.md) decides.
- Reserve ADR numbers per Issue, with a spare, before dispatch. Scan
  `origin/main`, open PRs, the Remote-Tracking Branches after a fetch,
  every local Worktree's Branch, and the reservations in every open Arc
  Ledger: the operator's own Worktrees take numbers too. ADR numbers may
  have gaps, so while another Arc is open, start your block ten above the
  highest number it holds, which leaves its later reservations clear of
  yours.
- Every checkout runs the tracked hooks in `.githooks/`, through its own
  `.venv`, once `core.hooksPath` names `.githooks`
  ([development setup](README.md#development-setup)). Never run
  `pre-commit install`, which pre-commit refuses while `core.hooksPath` is
  set, and never change `core.hooksPath` from a Worker: the setting is
  shared by every checkout.
- `scripts/maintain_docs.py` reads tracked files only: `git add -N` a new
  document before `--write-indexes`, and regenerate the indexes after
  every rebase, since sibling Workers add ADRs and documents too. A rebase
  whose only conflicts are those indexes, the measurements index's rows,
  the harness reference's evidence entries, the measurements index's and
  the harness reference's `date:` lines, or the entries of `CHANGELOG.md`,
  with both sides' rows and entries kept unchanged, stays content-preserving
  ([integration and rebase](#integration-and-rebase)).
- Give each Worker a share of the cores with `review_coverage.py --workers
  N`; [development setup](README.md#development-setup) records sixteen
  pytest workers failing where eight passed. Live Arcs split the machine's
  cores evenly unless the operator sets other shares, and each Worker's
  `N` comes out of its Arc's share: with two Arcs on 32 cores, each runs
  two Workers at `--workers 8`, or four at `--workers 4`.
- The brief's baseline gate is
  `uv run --locked python scripts/check_quality.py --skip-tests`, which
  takes seconds and changes no tracked file, then `uv run pytest -q -n N`,
  with the Worker's own `N`, on the test files covering what the Issue
  changes. Nothing runs CI on `main`
  itself, so a base can fail a test no PR's own run showed.
- CI checks out a PR's head alone, not its merge with `main`
  ([ADR 0045](docs/adr/0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md)),
  so a green run tested what will land only when the head contains
  `origin/main` (`git merge-base --is-ancestor origin/main <head>`). The
  `PR_BASE_SHA` in its `ci-revision-*` artifact
  (`gh run download <run> -p 'ci-revision-*'`) records only where `main`
  stood when the run began, not what the head contains.
- `code-review` reads the Issue itself
  ([issue tracker](docs/agents/issue-tracker.md)), so a brief gives it the
  Issue number, the review base and the evidence.
- A pinned harness experiment under `scripts/experiments/` runs in a
  disposable directory outside every Dashpot Project, with isolated
  configuration and every updater off (Codex
  `updater.autoUpdateEnabled=false`, Claude Code `DISABLE_AUTOUPDATER=1`).
  Its runner is detached with `setsid -f` and refuses to start under a
  harness process, whose ancestry would attach the fixture's hook records to
  the Lead's session. A new runner does so by calling `refuseInsideHarness`
  from [`start-guard.mjs`](scripts/experiments/start-guard.mjs) before it
  creates anything, which refuses inside a sandbox too; a retained runner
  keeps the check it was recorded with. Run a retained release read-only,
  through a fixture-local `PATH` symlink: Codex's under
  `~/.codex/packages/standalone/releases/`, Claude Code's under
  `~/.local/share/claude/versions/`. Codex's `/tmp/codex-daemon-<uid>/` and
  Claude Code's `/tmp/cc-daemon-<uid>/` are shared with the user's own
  sessions, so never delete either wholesale. Read process arguments with
  `ps -ww`.
- A Worker never launches a pinned experiment runner: it commits the runner
  and gives the Lead the exact command. The Lead, or a session working without
  one, launches each with only the variables the runner needs, and never a
  credential, which the process list would show:

  ```bash
  env -i PATH="$PATH" <NAME>=<value> setsid -f node <runner> <arguments> > <log> 2>&1
  ```

  From a sandboxed Codex session, that command is one escalation outside the
  sandbox, approved for that command alone. Under approval policy `never` Codex
  rejects it, so the Lead gives the operator the command to run. Never launch a
  runner inside a sandbox, Claude Code's included: a retained runner's
  ancestry check does not see the harness from there. Never grant the
  directory that holds the fixture to the Lead's session, nor to the fixture's
  own harness beyond what the scenario under test needs, since either changes
  the permissions being measured
  ([why](docs/proposals/codex-arc-provisioning.md#f10-the-fixture-parent-is-deliberately-not-writable)).
- A measurement runs once the code it measures has settled, and is re-run
  when a review fix changes a source its trace hashes. Check the hashes of
  each trace a PR commits against the PR head before requesting review, again
  after every later fix or rebase, and before merging, with
  `uv run python scripts/trace_drift.py <verify.mjs> <trace> [verifier
  argument ...]`. It runs the verifier with `--strict`; where the verifier
  takes no such flag, it runs it plainly and compares the trace's hashes
  itself. It lists each drifted source as changed by the PR's own diff or by
  `main` since the run's base. Where the trace records no base
  this checkout has, it uses the merge-base, says so, and cannot tell
  `main`'s drift apart. Every hashed source the PR itself changes must match
  the PR head; drift that `main` brought in after the run is recorded in the
  PR's validation section, not re-measured.
- The harnesses' lifecycle hooks bind to the observing tool install: a
  non-editable `uv tool install` of a chosen revision, not the main
  checkout's editable `.venv`, so a pull into the main checkout changes
  nothing that observes a live Arc
  ([development setup](README.md#development-setup)). The operator refreshes
  it and the harnesses with `scripts/refresh_tool.sh`, only when
  no Arc has a live Worker.

## Tracking and notes

**Do not create or rely on a private agent memory store.** Durable context
lives where humans read it: GitHub Issues (this Project's Issue Source) for
plans and follow-ups, the [README](README.md) and `docs/*.md` for shared project
context, and `docs/adr/` for decisions. If something is worth remembering,
record it there.

The Arc Ledger a Lead keeps under the bundled `dashpot-execute-issues`
skill is not such a store: it is one Arc's working record, written by that
Arc's Lead and by each of its Workers in that Worker's own file alone, in
the checkout's ignored `.dashpot/state/`, where the operator can read it.
It is closed with the Arc and never published, and the Arc's outcomes go to
GitHub by close-out
([ADR 0147](docs/adr/0147-keep-an-arcs-working-record-in-a-local-arc-ledger.md),
[ADR 0148](docs/adr/0148-let-workers-write-their-own-arc-ledger-files-and-commit-under-codexs-sandbox.md)).

## Agent skills

Installed skills such as `code-review` look up this section by heading and
read `docs/agents/` by path.

### Issue tracker

The Issue Source named above, via `gh`. The fetch command and its pitfalls are
in [docs/agents/issue-tracker.md](docs/agents/issue-tracker.md).

## Where rules live

Agent-facing rules and recurring gotchas belong in this file. Claude Code
loading notes belong in [CLAUDE.md](CLAUDE.md), which imports this file.

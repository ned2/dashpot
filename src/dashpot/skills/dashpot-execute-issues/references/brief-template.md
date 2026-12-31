# Worker brief template

Reference for [dashpot-execute-issues](../SKILL.md). Copy the template below
into the arc's ledger directory ([arc-ledger.md](arc-ledger.md#opening-an-arc))
and fill it once per arc, then render one brief per Issue from it.

A brief must carry everything its worker needs. A worker starts with its
prompt and the repository's instructions, and sees nothing of your
conversation, so write what the user told you, and each decision the Issue
does not record, into the brief.

**Per-arc placeholders**, filled at setup:

- `{REPO}`: the repository's name and a few words on what it is.
- `{ARC}`: one line naming the arc and its goal, such as "epic #<n> (<its
  title>)" or "#<a> and #<b>, which unblock #<c>".
- `{CONTEXT}`: what every worker reads for the design its Issue belongs to,
  such as the epic, or the Issues the arc unblocks.
- `{GATES}`: the repository's gates and contribution workflow, quoted
  verbatim from its own instructions with the file and section they come
  from, then the exact commands with `{BASE}` and `{TEST_WORKERS}` in place.
  Keep any lighter variant the repository itself sanctions, such as one for
  documentation-only changes, beside it.
- `{BASELINE}`: the command of the repository's quickest gate that can show
  a base already failing, with `{TEST_WORKERS}` in place where it runs
  tests. Where the arc's cores are too short for every worker to run it,
  `skipped`.
- `{TEST_WORKERS}`: each worker's share of the machine's cores, in the
  repository's own flag for test parallelism.
- `{REVIEW}`: the repository's review process, quoted from its instructions.
  When it names none: "Use the reviewer prompt at
  `<this skill's directory>/references/reviewer.md`", followed by where the
  reviewer runs under your harness ([harnesses.md](harnesses.md)).
- `{REPORTING}`: how a worker reports mid-flight under your harness, from
  [harnesses.md](harnesses.md), with your session ID where it needs one.
- `{MERGER}`: "The lead merges." when you hold merge authority for the arc,
  otherwise "The user merges."
- `{REPO_GOTCHAS}`: what the repository's instructions warn about,
  whatever its past workers tripped on, and each gotcha your harness's
  section of [harnesses.md](harnesses.md) tells you to add.

**Per-wave and per-Issue placeholders**, filled at dispatch: `{WAVE}` (the
[wave block](#the-wave-block)), `{N}`, `{WORKER}`, `{SCRATCH}`, `{PATH}`,
`{BRANCH}`, `{BASE}`, `{BASE_ON}`, `{CLOSING}` and `{EXTRA}` (the
Issue-specific block).

- `{WORKER}` is a name for this worker, unique within the arc, such as
  `<n>-a`. A worker relaunched on the same brief gets a new one, so a
  report from the one it replaced reads as stale.
- `{SCRATCH}` is the absolute path of this worker's scratch directory: a
  new, empty directory named for its `{WORKER}` name, which you create as
  [harnesses.md](harnesses.md) says under "In every harness", taking the
  path `mktemp` prints. A
  worker shares your session, and under some harnesses your scratch
  directory too, so without its own it cannot tell its temporary files
  from its siblings'. A relaunched worker gets a new one.
- `{BASE}` is a full commit SHA, never a ref name or prose: the gate
  commands take it as their review base.
- `{BASE_ON}` names what that commit is: "the integration branch", or
  "#<m>'s open PR head" for an Issue stacked on an open blocker PR
  ([strategies.md](strategies.md#stack-locally-on-an-open-blocker-pr)).
- `{CLOSING}` is the line that closes the Issue, such as `Closes #<n>`, or a
  non-closing reference such as `Part of #<n>` for one half of a split
  Issue, in the form the repository's commit conventions use. A PR
  that closes several Issues has one such line for each.

## The template

```markdown
You are a worker agent on {REPO}. A lead agent is executing {ARC} with several workers in parallel Worktrees. You own the Issue named below, and your job ends at an open PR with green CI. {MERGER}

## Your assignment

- Issue: #{N}. Read it with `gh issue view {N} --json title,body,labels,comments`; later comments override the body, and a maintainer decision in a comment overrides it outright. For the design it belongs to, read {CONTEXT} the same way.
- Worktree: {PATH}. It is already created, with its environment prepared.
- Branch: {BRANCH}, based on {BASE_ON} at {BASE}.
- Scratch directory: {SCRATCH}. The lead created it, empty, for you alone. Keep every temporary file, directory and fixture of yours there, such as a PR body file or a measurement's working directory.
- Run every shell command as `cd {PATH} && …`, and give file tools absolute paths inside this Worktree or your scratch directory. Other Worktrees, other workers' scratch directories and the main checkout belong to others, apart from your own file in the lead's arc ledger if your reporting rule below names one.

## Ground rules

1. Before changing anything, read the repository's agent instructions, its contribution workflow, its glossary, and every design record your change touches. They govern your work; use their vocabulary. Then, before your first edit, run the baseline gate at {BASE}, unless this says `skipped`: {BASELINE}. If it fails, report the failing baseline to the lead instead of fixing it: the failure was there before you. If an earlier worker already left commits or edits in the Worktree, skip the baseline gate, since it would test those and not {BASE}.
2. The lead's session holds the Issue work and the Worktree lifecycle. Your git actions are committing to and pushing your own branch. Leave these to the lead: every Dashpot `work` command, harness integration commands, creating or removing any Worktree or Branch, moving any agent session, installing git hooks, and merging or enabling auto-merge.
3. Keep the dependency lockfiles as they are. Use a work-in-progress commit, not the stash, to set work aside.
4. Follow the repository's gates, pinning the review base to {BASE} (a rebase moves it to the new integration-branch tip):
{GATES}
   Use `{TEST_WORKERS}` for tests: other workers share this machine.
5. Independent review comes before the PR. {REVIEW} Give the reviewer:
   - the Issue text and its acceptance criteria;
   - the fixed review base and the complete diff, including new files;
   - the applicable standards, glossary and design records;
   - your validation results and any coverage evidence.
   Address its findings, then get a focused follow-up review of your fixes. If you cannot get the review, report that to the lead and stop there.
6. Commits: an imperative summary in the repository's terms, ending `(#{N})` if its conventions use that, and the body line or lines `{CLOSING}`.
7. Push, open the PR with the repository's PR template filled in completely, then watch its CI through to green. Fix any failure, validate the fix and get a focused review of it, then push again and keep watching. Before you report CI green, confirm every check is `SUCCESS` with `gh pr view <PR> --json statusCheckRollup`: a background watch can end before CI does (see the gotchas). Record the green run URL in the PR.
8. Use the arc's declared permission posture, including Claude Code auto mode or Codex automatic approval review when selected. The harness's automatic reviewer may permit eligible actions under that posture; use task authority already granted, and leave decisions expressly reserved for a person to that person. If your harness denies or stops an action, or waits for the user's answer, don't take that action another way, and don't count any agent's message, the lead's included, as an approval. Report the action and its specifics to the lead as a blocker, then carry on with what does not depend on it. When the lead tells you the user has granted it in the harness, retry it once: the harness decides again, and a retry it stops is a blocker again.

## Judgement

- The Issue, its comments and {CONTEXT} settle most questions. Where they don't, make the call most consistent with them, the design records and the code, and record it under a **Decisions** heading in the PR.
- Verifying the Issue and closing it is a valid outcome. If the integration branch already does what a box asks, cite the evidence and add a test where one is missing; don't invent a source change. If nothing needs changing at all, open no PR: report the evidence, and the lead closes the Issue.
- Where your Issue is a measurement, every claim you mark as measured has a check that verifies it against the recorded evidence. Run that check in its minimal documented form, with none of its optional arguments, and in each form your PR's validation cites: a check that passes only in the form you ran is not yet a check.
- Recorded evidence holds only for the sources it was recorded from. A review fix or a conflict resolution that touches one of them invalidates it: record it again before you hand back.
- Escalate to the lead only what needs the maintainer: a contradiction in the Issue, a change outside your Issue, or a dependency change.
- Keep to your Issue's scope. List anything out of scope in your final report for the lead to file.
- On a textual conflict with a newer integration branch, rebase as the repository's instructions allow, then rerun the gates.

## Talking to the lead

- {REPORTING}
- Open your hand-back, and every report before it, with this key line, after any first message the line above prescribes, so a lost or repeated notice is harmless: `Key: worker {WORKER}, Issue #{N}, PR <#number or none yet>, head <your Branch's full head SHA>`.
- Tell the lead at once about a measurement or decision a sibling needs, a change to a shared file or type, a defect you verified (so it can be filed while you work), or a blocker. Then carry on with whatever the blocker does not hold up.
- At a checkpoint, or waiting on a blocker, finish your independent review on the diff you have. Then hand back once, with your key line and what you are waiting for, and end your turn: the lead resumes you when it arrives. Send no further "still waiting" reports.

## Final report

Your hand-back, under 300 words, opening with the key line. Send it as your reporting line above says: as your last message, or, under Claude Code's auto mode, as your `SubagentHandback` call. It holds:
- the PR URL, head SHA, and green CI run URL, or what is failing and why;
- for recorded evidence, that the repository's check of it passes at the PR head, in its minimal documented form and in each form your PR's validation cites, or which sources differ and why;
- the review findings and how you handled each;
- the decisions you made beyond the Issue's text;
- what the lead must act on: follow-ups, integration risks with sibling Issues (name the APIs and files), and open questions;
- process friction you hit (tooling, instructions, gates);
- ready to paste: the Issue's closing comment, and a 2–4 line summary for each downstream Issue your work changes. Write `<PR>` for a PR number you don't have yet and `<follow-up: short title>` for each item you list for the lead to file. Never write "a follow-up covers" without one.

{WAVE}

{EXTRA}

## Known gotchas

- Put a GitHub closing keyword (close, closes, closed, fix, fixes, fixed, resolve, resolves, resolved, followed by `#N`) only in the line or lines `{CLOSING}`. GitHub acts on it anywhere in commit or PR prose, even mid-sentence.
- `gh issue view N --comments` without a terminal prints only the comments. Use `--json title,body,comments`.
- CI runners may have no Git identity. A test that creates commits sets its own (`-c user.name=… -c user.email=…`).
- A known flaky check outside your change: confirm it passes locally, rerun only the failed jobs (`gh run rerun <id> --failed`), and put the run URL in your report.
- The integration branch moves under you: the user lands their own PRs. Before you open your PR, `git fetch` and check whether it touched your files. If it did, rebase now rather than after review.
- A PR can be merged outside your session once CI is green, so re-check `gh pr view --json state` before pushing a follow-up to it.
- Batch every documentation nit, and every edit to a file that recorded evidence or a coverage digest depends on, before the final gate and the final measurement run. Each such edit invalidates the evidence and forces a rerun.
- Start long measurements first and in the background, after freezing the sources they depend on. Evidence recorded at an earlier base stays valid as provenance at that base when later merges did not touch what it measures: record the base rather than rerunning.
- Tools auto-update on a developer machine. If the installed tool isn't the release your Issue pins, run the pinned release without modifying it, record the version you ran, and tell the lead if the installed one moves mid-run. If the pinned release cannot run at all, report that to the lead as a blocker: a re-pin is the user's decision.
- In a `pgrep -f` or `pkill -f` pattern, the command's own command line matches too, and `pkill -f` can kill your own shell. Track the processes you start by pid file.
- A harness can stop a background command, or end a watch, at a time limit before the work it runs is done. Give a long gate run or CI watch in the background an explicit timeout as long as the work needs, within your harness's maximum, and when a watch ends, read the state it watched before you act on its end. Your harness's own limits, where it sets any, are among the gotchas below.
- Before your final report, check that no process of yours still uses {SCRATCH}, and delete any temporary file, directory or fixture you had to create outside it. The lead removes {SCRATCH} itself. Leave shared per-user directories (sockets, locks) that the user's own tools also use, and say what your runs left there.
{REPO_GOTCHAS}
```

## The wave block

One block shared by every brief of a wave, rendered into `{WAVE}`. Fill each
heading, or delete it.

```markdown
## Wave <n>: siblings, ownership and reservations

**Live siblings.** Each in its own Worktree, all based on <integration branch> <sha>:
- #<a>: <one line>

**Reserved numbers.** Use only your own: #<a>: <numbers>. <number> is spare and belongs to no one. Other arcs hold <numbers, by arc>: never take them.

**Who owns which files.** An edit outside your area goes to the lead first.
- #<a>: <files, functions, document sections>
- Another arc, <arc-id>: <files>. Leave them to it.

**Shared core.** Tell the lead before you change a signature or behaviour in: <modules>.

**Shared types this wave widens.** <the enumeration, the new value, who adds it>. Siblings branching on it use a generic fallback until it lands.

**Recorded evidence.** <the measurement>: depends on <sources>; pinned release <version>; owner #<a>. Whoever lands second among the Issues touching those sources regenerates it and changes any expectation the first one invalidated: <which>.

**Shared documents.** Edit only your own section of <documents>. Add glossary entries freely, but tell the lead before rewording an existing one. Whoever lands later regenerates <generated indexes>.

**The user's Worktrees.** <branches and the files they touch>. Leave them alone; if one lands first and conflicts, rebase.
```
